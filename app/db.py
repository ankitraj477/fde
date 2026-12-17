from collections.abc import Generator
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def load_env_file(env_path: Path = Path(".env")) -> None:
    """Load key=value pairs from .env without overriding existing environment variables."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned = value.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
            cleaned = cleaned[1:-1]
        os.environ.setdefault(key.strip(), cleaned)


def to_psycopg_url(url: str) -> str:
    """Normalize postgres:// or postgresql+psycopg:// to postgresql:// for Psycopg 3."""
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://"):]
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


def to_alembic_url(url: str) -> str:
    """Normalize postgres:// or postgresql:// to postgresql+psycopg:// for Alembic."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def get_database_url() -> str:
    load_env_file()
    raw = os.environ.get(
        "DATABASE_URL", "postgresql://synq:synq_local_dev@localhost:5432/synq_fde"
    )
    return to_psycopg_url(raw)


def get_migration_url() -> str:
    load_env_file()
    raw = (
        os.environ.get("DIRECT_DATABASE_URL")
        or os.environ.get("DATABASE_URL_UNPOOLED")
        or get_database_url()
    )
    return to_psycopg_url(raw)


pool = ConnectionPool(
    conninfo=get_database_url(),
    min_size=1,
    max_size=10,
    kwargs={"row_factory": dict_row, "autocommit": True},
    check=ConnectionPool.check_connection,
    open=False,
)


def get_conn() -> Generator[psycopg.Connection, None, None]:
    """Yield one pooled Psycopg 3 connection per HTTP request."""
    with pool.connection() as conn:
        yield conn
