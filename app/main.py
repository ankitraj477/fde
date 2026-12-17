from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
import psycopg

from app.answers import AnswerRequest, AnswerResponse, answer_payment_terms
from app.auth import Identity, require_feed, require_reader
from app.db import get_conn, load_env_file, pool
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


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    """Serve the minimal HTML/CSS test page."""
    return FileResponse(INDEX_HTML)


@app.get("/dev/identities", include_in_schema=False)
def dev_identities() -> list[dict[str, str]]:
    """Local-only helper for the UI dropdown; disabled unless ENABLE_DEV_TOKEN_PICKER=true."""
    load_env_file()
    if os.environ.get("ENABLE_DEV_TOKEN_PICKER", "").lower() != "true":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    entries = [
        ("alder_ops", "Alder — Operations (Reader)", "alder", "operations", "ALDER_OPS_TOKEN"),
        ("alder_finance", "Alder — Finance (Reader)", "alder", "finance", "ALDER_FINANCE_TOKEN"),
        ("alder_feed", "Alder — Feed (Writer)", "alder", "feed", "ALDER_FEED_TOKEN"),
        ("birch_ops", "Birch — Operations (Reader)", "birch", "operations", "BIRCH_OPS_TOKEN"),
        ("birch_finance", "Birch — Finance (Reader)", "birch", "finance", "BIRCH_FINANCE_TOKEN"),
        ("birch_feed", "Birch — Feed (Writer)", "birch", "feed", "BIRCH_FEED_TOKEN"),
    ]
    return [
        {
            "id": ident_id,
            "name": display_name,
            "company_id": company_id,
            "role": role,
            "token": os.environ.get(env_key, ""),
        }
        for ident_id, display_name, company_id, role, env_key in entries
        if os.environ.get(env_key)
    ]


@app.get("/dev/state", include_in_schema=False)
def dev_state(
    company_id: str = "alder", conn: psycopg.Connection = Depends(get_conn)
) -> dict:
    """Local-only database inspector for the UI; disabled unless ENABLE_DEV_TOKEN_PICKER=true."""
    load_env_file()
    if os.environ.get("ENABLE_DEV_TOKEN_PICKER", "").lower() != "true":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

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
