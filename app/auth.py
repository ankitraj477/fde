from dataclasses import dataclass
import hashlib

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg

from app.db import get_conn

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    """Server-side identity resolved from a Bearer token."""

    label: str
    company_id: str
    role: str


def hash_token(raw_token: str) -> str:
    """Hash a token with SHA-256 so raw secrets are never stored in PostgreSQL."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def get_current_identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    conn: psycopg.Connection = Depends(get_conn),
) -> Identity:
    """Look up the Bearer token in api_credentials and return its company and role."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token.",
        )

    row = conn.execute(
        "SELECT label, company_id, role FROM api_credentials WHERE token_hash = %s",
        (hash_token(credentials.credentials),),
    ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        )

    return Identity(label=row["label"], company_id=row["company_id"], role=row["role"])


def require_feed(identity: Identity = Depends(get_current_identity)) -> Identity:
    if identity.role != "feed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reader credentials cannot ingest events.",
        )
    return identity


def require_reader(identity: Identity = Depends(get_current_identity)) -> Identity:
    if identity.role not in ("operations", "finance"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Feed credentials cannot query answers.",
        )
    return identity
