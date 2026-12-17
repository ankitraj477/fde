from contextlib import asynccontextmanager
from pathlib import Path
import secrets

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
import psycopg
from pydantic import BaseModel

from app.answers import AnswerRequest, AnswerResponse, answer_payment_terms
from app.auth import Identity, hash_token, require_feed, require_reader
from app.db import get_conn, pool
from app.ingestion import EventIn, EventOut, ingest_event


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open(wait=True)
    try:
        yield
    finally:
        pool.close()


app = FastAPI(title="Synq AI Procurement Terms Service", lifespan=lifespan)

INDEX_HTML = Path(__file__).resolve().parent / "static" / "index.html"


UI_IDENTITIES = {
    "alder_ops": ("Alder — Operations (Reader)", "alder", "operations"),
    "alder_finance": ("Alder — Finance (Reader)", "alder", "finance"),
    "alder_feed": ("Alder — Feed (Writer)", "alder", "feed"),
    "birch_ops": ("Birch — Operations (Reader)", "birch", "operations"),
    "birch_finance": ("Birch — Finance (Reader)", "birch", "finance"),
    "birch_feed": ("Birch — Feed (Writer)", "birch", "feed"),
}


class UiTokenRequest(BaseModel):
    identity: str


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    """Serve the HTML/CSS test page."""
    return FileResponse(INDEX_HTML)


@app.get("/ui/identities", include_in_schema=False)
def ui_identities() -> list[dict[str, str]]:
    return [
        {"id": k, "name": name, "company_id": company_id, "role": role}
        for k, (name, company_id, role) in UI_IDENTITIES.items()
    ]


@app.post("/ui/token", include_in_schema=False)
def ui_issue_token(
    body: UiTokenRequest, conn: psycopg.Connection = Depends(get_conn)
) -> dict[str, str]:
    """Generate a token for the chosen identity, store its hash in Postgres, and return it."""
    if body.identity not in UI_IDENTITIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown identity")

    name, company_id, role = UI_IDENTITIES[body.identity]
    raw_token = f"synq_ui_{body.identity}_{secrets.token_urlsafe(24)}"
    ui_label = f"ui_{body.identity}"

    with conn.transaction():
        conn.execute(
            """
            INSERT INTO api_credentials (token_hash, label, company_id, role)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (label) DO UPDATE
            SET token_hash = EXCLUDED.token_hash,
                company_id = EXCLUDED.company_id,
                role = EXCLUDED.role
            """,
            (hash_token(raw_token), ui_label, company_id, role),
        )

    return {
        "id": body.identity,
        "name": name,
        "company_id": company_id,
        "role": role,
        "token": raw_token,
    }


@app.get("/ui/state", include_in_schema=False)
def ui_state(
    company_id: str = "alder", conn: psycopg.Connection = Depends(get_conn)
) -> dict:
    docs = conn.execute(
        """
        SELECT company_id, document_id, latest_revision, operation, supplier, visibility, excerpt, is_withdrawn
        FROM documents
        WHERE company_id = %s
        ORDER BY document_id ASC
        """,
        (company_id,),
    ).fetchall()

    events = conn.execute(
        """
        SELECT id, event_id, document_id, revision, status, created_at
        FROM ingest_events
        WHERE company_id = %s
        ORDER BY id DESC
        LIMIT 20
        """,
        (company_id,),
    ).fetchall()

    for e in events:
        if e.get("created_at") is not None:
            e["created_at"] = e["created_at"].isoformat()

    return {"company_id": company_id, "documents": docs, "events": events}


@app.get("/health")
def health_check(conn: psycopg.Connection = Depends(get_conn)) -> dict[str, str]:
    """Readiness probe verifying PostgreSQL connectivity."""
    try:
        conn.execute("SELECT 1")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not reachable.",
        ) from exc
    return {"status": "ok"}


@app.post("/events", response_model=EventOut, status_code=status.HTTP_200_OK)
def post_event(
    event: EventIn,
    identity: Identity = Depends(require_feed),
    conn: psycopg.Connection = Depends(get_conn),
) -> EventOut:
    """Ingest one document event for the authenticated feed's company."""
    return ingest_event(conn=conn, company_id=identity.company_id, event=event)


@app.post(
    "/answers",
    response_model=AnswerResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
)
def post_answer(
    body: AnswerRequest,
    identity: Identity = Depends(require_reader),
    conn: psycopg.Connection = Depends(get_conn),
) -> AnswerResponse:
    """Answer 'What are the payment terms?' from latest visible company documents."""
    return answer_payment_terms(
        conn=conn,
        company_id=identity.company_id,
        role=identity.role,
        supplier=body.supplier,
    )
