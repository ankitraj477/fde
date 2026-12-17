from concurrent.futures import ThreadPoolExecutor
import threading

from fastapi import HTTPException
import psycopg
from psycopg.rows import dict_row

from app.ingestion import EventIn, ingest_event
from tests.conftest import get_test_db_url


def test_concurrent_out_of_order_revisions_keep_highest() -> None:
    """Simultaneous PostgreSQL connections racing revisions 1..6 must end at revision 6."""
    revisions = [1, 4, 2, 6, 3, 5]
    barrier = threading.Barrier(len(revisions))
    db_url = get_test_db_url()

    def send_revision(rev: int) -> str:
        event = EventIn(
            event_id=f"conc-rev-{rev}",
            document_id="conc-doc-01",
            revision=rev,
            operation="upsert",
            supplier="Kite Bearings",
            visibility="operations",
            excerpt=f"Payment terms: net {rev * 10} days.",
        )
        with psycopg.connect(db_url, row_factory=dict_row, autocommit=True) as conn:
            barrier.wait()
            return ingest_event(conn=conn, company_id="alder", event=event).status

    with ThreadPoolExecutor(max_workers=len(revisions)) as pool:
        statuses = list(pool.map(send_revision, revisions))

    assert all(s in {"applied", "stale"} for s in statuses)
    assert "applied" in statuses

    with psycopg.connect(db_url, row_factory=dict_row) as conn:
        doc = conn.execute(
            """
            SELECT latest_revision, excerpt
            FROM documents
            WHERE company_id = 'alder' AND document_id = 'conc-doc-01'
            """
        ).fetchone()
        assert doc["latest_revision"] == 6
        assert doc["excerpt"] == "Payment terms: net 60 days."

        count = conn.execute(
            """
            SELECT COUNT(*) AS c
            FROM ingest_events
            WHERE company_id = 'alder' AND document_id = 'conc-doc-01'
            """
        ).fetchone()["c"]
        assert count == 6


def test_concurrent_exact_retries_preserve_single_record() -> None:
    """Simultaneous exact retries with the same event_id must apply once and retry the rest."""
    worker_count = 6
    barrier = threading.Barrier(worker_count)
    db_url = get_test_db_url()

    def send_retry(_: int) -> str:
        event = EventIn(
            event_id="conc-same-evt",
            document_id="conc-doc-02",
            revision=1,
            operation="upsert",
            supplier="Kite Bearings",
            visibility="operations",
            excerpt="Payment terms: net 30 days.",
        )
        with psycopg.connect(db_url, row_factory=dict_row, autocommit=True) as conn:
            barrier.wait()
            return ingest_event(conn=conn, company_id="alder", event=event).status

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        statuses = list(pool.map(send_retry, range(worker_count)))

    assert statuses.count("applied") == 1
    assert statuses.count("retry") == worker_count - 1


def test_concurrent_duplicate_and_conflicting_revisions() -> None:
    """Simultaneous requests at the same revision enforce duplicate_revision vs 409."""
    db_url = get_test_db_url()

    barrier_dup = threading.Barrier(2)

    def send_dup(idx: int) -> str:
        event = EventIn(
            event_id=f"conc-dup-{idx}",
            document_id="conc-doc-03",
            revision=2,
            operation="upsert",
            supplier="Kite Bearings",
            visibility="operations",
            excerpt="Payment terms: net 45 days.",
        )
        with psycopg.connect(db_url, row_factory=dict_row, autocommit=True) as conn:
            barrier_dup.wait()
            return ingest_event(conn=conn, company_id="alder", event=event).status

    with ThreadPoolExecutor(max_workers=2) as pool:
        dup_statuses = sorted(pool.map(send_dup, [1, 2]))

    assert dup_statuses == ["applied", "duplicate_revision"]

    barrier_conf = threading.Barrier(2)

    def send_conflict(net_days: int) -> int | str:
        event = EventIn(
            event_id=f"conc-conf-{net_days}",
            document_id="conc-doc-04",
            revision=1,
            operation="upsert",
            supplier="Kite Bearings",
            visibility="operations",
            excerpt=f"Payment terms: net {net_days} days.",
        )
        with psycopg.connect(db_url, row_factory=dict_row, autocommit=True) as conn:
            barrier_conf.wait()
            try:
                return ingest_event(conn=conn, company_id="alder", event=event).status
            except HTTPException as exc:
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send_conflict, [30, 60]))

    assert results.count("applied") == 1
    assert results.count(409) == 1
