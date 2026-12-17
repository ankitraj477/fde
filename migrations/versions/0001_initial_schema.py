"""Initial SQL schema for Synq FDE service

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-16

"""
from typing import Sequence, Union

from alembic import op


revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE api_credentials (
            id SERIAL PRIMARY KEY,
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            label VARCHAR(64) NOT NULL UNIQUE,
            company_id VARCHAR(64) NOT NULL,
            role VARCHAR(32) NOT NULL CHECK (role IN ('feed', 'operations', 'finance')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )

    op.execute(
        """
        CREATE TABLE documents (
            company_id VARCHAR(64) NOT NULL,
            document_id VARCHAR(128) NOT NULL,
            latest_revision INTEGER NOT NULL DEFAULT 0,
            operation VARCHAR(16) NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
            supplier VARCHAR(256),
            supplier_normalized VARCHAR(256),
            visibility VARCHAR(32) CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
            excerpt TEXT,
            is_withdrawn BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (company_id, document_id)
        );
        """
    )

    op.execute(
        """
        CREATE INDEX ix_documents_company_supplier
        ON documents (company_id, supplier_normalized);
        """
    )

    op.execute(
        """
        CREATE TABLE document_revisions (
            company_id VARCHAR(64) NOT NULL,
            document_id VARCHAR(128) NOT NULL,
            revision INTEGER NOT NULL CHECK (revision > 0),
            business_hash VARCHAR(64) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (company_id, document_id, revision)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE ingest_events (
            id BIGSERIAL PRIMARY KEY,
            company_id VARCHAR(64) NOT NULL,
            event_id VARCHAR(128) NOT NULL,
            document_id VARCHAR(128) NOT NULL,
            revision INTEGER NOT NULL CHECK (revision > 0),
            payload_hash VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL CHECK (status IN ('applied', 'stale', 'duplicate_revision')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_ingest_events_company_event UNIQUE (company_id, event_id)
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ingest_events;")
    op.execute("DROP TABLE IF EXISTS document_revisions;")
    op.execute("DROP INDEX IF EXISTS ix_documents_company_supplier;")
    op.execute("DROP TABLE IF EXISTS documents;")
    op.execute("DROP TABLE IF EXISTS api_credentials;")
