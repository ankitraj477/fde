import re
from typing import Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, field_validator

SUPPORTED_QUESTION = "what are the payment terms?"
PAYMENT_TERMS_LINE_RE = re.compile(r"^Payment terms: net (\d+) days\.$")


class AnswerRequest(BaseModel):
    """Validated request body for POST /answers."""

    model_config = ConfigDict(extra="forbid")

    supplier: str = Field(..., min_length=1, max_length=256)
    question: str = Field(..., min_length=1, max_length=512)

    @field_validator("supplier")
    @classmethod
    def supplier_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("supplier must not be blank.")
        return cleaned

    @field_validator("question")
    @classmethod
    def question_must_be_supported(cls, value: str) -> str:
        if value.strip().lower() != SUPPORTED_QUESTION:
            raise ValueError("Unsupported question. Only 'What are the payment terms?' is supported.")
        return value.strip()


class CitationOut(BaseModel):
    document_id: str
    revision: int
    line: str


class AnswerResponse(BaseModel):
    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    supplier: str
    net_days: int | None = None
    citations: list[CitationOut] = Field(default_factory=list)


def extract_payment_term_lines(excerpt: str) -> list[tuple[str, int]]:
    """Return all (exact_line, net_days) matches matching 'Payment terms: net N days.'."""
    matches: list[tuple[str, int]] = []
    for raw_line in excerpt.splitlines():
        line = raw_line.strip()
        match = PAYMENT_TERMS_LINE_RE.match(line)
        if match is None:
            continue
        net_days = int(match.group(1))
        if net_days > 0:
            matches.append((line, net_days))
    return matches


def answer_payment_terms(
    conn: psycopg.Connection, company_id: str, role: str, supplier: str
) -> AnswerResponse:
    """Deterministically answer 'What are the payment terms?' using latest visible docs."""
    supplier_clean = supplier.strip()
    allowed_visibilities = ["operations", "finance"] if role == "finance" else ["operations"]

    visible_docs = conn.execute(
        """
        SELECT document_id, latest_revision, excerpt
        FROM documents
        WHERE company_id = %s
          AND supplier_normalized = %s
          AND is_withdrawn = FALSE
          AND latest_revision > 0
          AND visibility = ANY(%s)
        ORDER BY document_id ASC
        """,
        (company_id, supplier_clean.lower(), allowed_visibilities),
    ).fetchall()

    citations: list[CitationOut] = []
    observed_days: set[int] = set()

    for doc in visible_docs:
        if not doc["excerpt"]:
            continue
        for line, net_days in extract_payment_term_lines(doc["excerpt"]):
            observed_days.add(net_days)
            citations.append(
                CitationOut(
                    document_id=doc["document_id"],
                    revision=doc["latest_revision"],
                    line=line,
                )
            )

    if not citations:
        return AnswerResponse(status="insufficient_evidence", supplier=supplier_clean, citations=[])

    if len(observed_days) == 1:
        return AnswerResponse(
            status="answered",
            supplier=supplier_clean,
            net_days=next(iter(observed_days)),
            citations=citations,
        )

    return AnswerResponse(status="conflicting_evidence", supplier=supplier_clean, citations=citations)
