import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

from app.auth import hash_token
from app.db import get_database_url, to_alembic_url, to_psycopg_url
from app.main import app


TEST_TOKENS = {
    "alder_feed": ("alder", "feed", "test-alder-feed-token"),
    "birch_feed": ("birch", "feed", "test-birch-feed-token"),
    "alder_ops": ("alder", "operations", "test-alder-ops-token"),
    "alder_finance": ("alder", "finance", "test-alder-finance-token"),
    "birch_ops": ("birch", "operations", "test-birch-ops-token"),
    "birch_finance": ("birch", "finance", "test-birch-finance-token"),
}


def get_test_db_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL") or get_database_url()
    return to_psycopg_url(raw)


@pytest.fixture(scope="session", autouse=True)
def apply_migrations() -> None:
    """Ensure the test PostgreSQL database is migrated to the latest Alembic head."""
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))
    alembic_cfg.set_main_option("sqlalchemy.url", to_alembic_url(get_test_db_url()))
    command.upgrade(alembic_cfg, "head")


@pytest.fixture(autouse=True)
def clean_database() -> None:
    """Reset all tables and seed predictable test credentials before each test."""
    with psycopg.connect(get_test_db_url(), row_factory=dict_row) as conn:
        with conn.transaction():
            conn.execute(
                "TRUNCATE TABLE ingest_events, document_revisions, documents, api_credentials RESTART IDENTITY"
            )
            for label, (company_id, role, raw_token) in TEST_TOKENS.items():
                conn.execute(
                    """
                    INSERT INTO api_credentials (token_hash, label, company_id, role)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (hash_token(raw_token), label, company_id, role),
                )


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


def auth_headers(identity_label: str) -> dict[str, str]:
    _, _, token = TEST_TOKENS[identity_label]
    return {"Authorization": f"Bearer {token}"}
