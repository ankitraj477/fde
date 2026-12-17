import hashlib
import json
from typing import Literal

from fastapi import HTTPException, status
import psycopg
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


class EventIn(BaseModel):
    """Validated JSON payload for POST /events."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1, max_length=128)
    document_id: str = Field(..., min_length=1, max_length=128)
    revision: StrictInt = Field(..., gt=0)
    operation: Literal["upsert", "withdraw"]
    supplier: str | None = Field(default=None, max_length=256)
    visibility: Literal["operations", "finance"] | None = None
    excerpt: str | None = None

    @field_validator("event_id", "document_id")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Field must not be blank.")
        return value

    @model_validator(mode="after")
    def validate_operation_fields(self) -> "EventIn":
        optional_fields = {"supplier", "visibility", "excerpt"}

        if self.operation == "upsert":
            if self.supplier is None or not self.supplier.strip():
                raise ValueError("supplier is required and cannot be blank for upsert.")
            if self.visibility is None:
                raise ValueError("visibility is required for upsert.")
            if self.excerpt is None:
                raise ValueError("excerpt is required for upsert.")

        if self.operation == "withdraw":
            provided = optional_fields.intersection(self.model_fields_set)
            if provided:
                raise ValueError(f"Fields {sorted(provided)} must be omitted for withdraw.")

        return self


class EventOut(BaseModel):
    """Response returned by POST /events."""

    status: Literal["applied", "stale", "retry", "duplicate_revision"]
    event_id: str
    document_id: str
    revision: int


def canonical_hash(data: dict) -> str:
    """Hash a dict with sorted keys so JSON key order never affects comparisons."""
    serialized = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _check_existing_event(
    conn: psycopg.Connection, company_id: str, event: EventIn, payload_hash: str
) -> EventOut | None:
    existing = conn.execute(
        "SELECT payload_hash FROM ingest_events WHERE company_id = %s AND event_id = %s",
        (company_id, event.event_id),
    ).fetchone()

    if existing is None:
        return None

    if existing["payload_hash"] != payload_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Event '{event.event_id}' already exists with different payload.",
        )

    return EventOut(
        status="retry",
        event_id=event.event_id,
        document_id=event.document_id,
        revision=event.revision,
    )


def ingest_event(conn: psycopg.Connection, company_id: str, event: EventIn) -> EventOut:
    """Atomically record an event, enforce idempotency, and keep only the highest revision."""
    payload_hash = canonical_hash(event.model_dump(exclude_unset=True))
    business_hash = canonical_hash(
        {
            "operation": event.operation,
            "supplier": event.supplier,
            "visibility": event.visibility,
            "excerpt": event.excerpt,
        }
    )

    retry_result = _check_existing_event(conn, company_id, event, payload_hash)
    if retry_result is not None:
        return retry_result

    try:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO documents (
                    company_id, document_id, latest_revision, operation, is_withdrawn, updated_at
                )
                VALUES (%s, %s, 0, 'upsert', FALSE, NOW())
                ON CONFLICT (company_id, document_id) DO NOTHING
                """,
                (company_id, event.document_id),
            )
            doc = conn.execute(
                """
                SELECT latest_revision FROM documents
                WHERE company_id = %s AND document_id = %s
                FOR UPDATE
                """,
                (company_id, event.document_id),
            ).fetchone()

            retry_result = _check_existing_event(conn, company_id, event, payload_hash)
            if retry_result is not None:
                return retry_result

            existing_rev = conn.execute(
                """
                SELECT business_hash FROM document_revisions
                WHERE company_id = %s AND document_id = %s AND revision = %s
                """,
                (company_id, event.document_id, event.revision),
            ).fetchone()

            if existing_rev is not None:
                if existing_rev["business_hash"] != business_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Conflicting contents for document '{event.document_id}' at revision {event.revision}.",
                    )
                outcome = "duplicate_revision"
            else:
                conn.execute(
                    """
                    INSERT INTO document_revisions (company_id, document_id, revision, business_hash)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (company_id, event.document_id, event.revision, business_hash),
                )

                if event.revision > doc["latest_revision"]:
                    if event.operation == "withdraw":
                        conn.execute(
                            """
                            UPDATE documents
                            SET latest_revision = %s,
                                operation = 'withdraw',
                                supplier = NULL,
                                supplier_normalized = NULL,
                                visibility = NULL,
                                excerpt = NULL,
                                is_withdrawn = TRUE,
                                updated_at = NOW()
                            WHERE company_id = %s AND document_id = %s
                            """,
                            (event.revision, company_id, event.document_id),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE documents
                            SET latest_revision = %s,
                                operation = 'upsert',
                                supplier = %s,
                                supplier_normalized = %s,
                                visibility = %s,
                                excerpt = %s,
                                is_withdrawn = FALSE,
                                updated_at = NOW()
                            WHERE company_id = %s AND document_id = %s
                            """,
                            (
                                event.revision,
                                event.supplier,
                                event.supplier.strip().lower() if event.supplier else None,
                                event.visibility,
                                event.excerpt,
                                company_id,
                                event.document_id,
                            ),
                        )
                    outcome = "applied"
                else:
                    outcome = "stale"

            conn.execute(
                """
                INSERT INTO ingest_events (
                    company_id, event_id, document_id, revision, payload_hash, status
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    company_id,
                    event.event_id,
                    event.document_id,
                    event.revision,
                    payload_hash,
                    outcome,
                ),
            )

        return EventOut(
            status=outcome,
            event_id=event.event_id,
            document_id=event.document_id,
            revision=event.revision,
        )

    except UniqueViolation:
        retry_result = _check_existing_event(conn, company_id, event, payload_hash)
        if retry_result is not None:
            return retry_result
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting concurrent event or revision.",
        )
