import json

import psycopg
from psycopg.rows import dict_row

from tests.conftest import auth_headers, get_test_db_url


def _upsert_payload(
    event_id: str,
    document_id: str = "terms-01",
    revision: int = 1,
    supplier: str = "Kite Bearings",
    visibility: str = "operations",
    excerpt: str = "Standard terms.\nPayment terms: net 30 days.",
) -> dict:
    return {
        "event_id": event_id,
        "document_id": document_id,
        "revision": revision,
        "operation": "upsert",
        "supplier": supplier,
        "visibility": visibility,
        "excerpt": excerpt,
    }


def _fetch_document(company_id: str, document_id: str) -> dict | None:
    with psycopg.connect(get_test_db_url(), row_factory=dict_row) as conn:
        return conn.execute(
            """
            SELECT * FROM documents
            WHERE company_id = %s AND document_id = %s
            """,
            (company_id, document_id),
        ).fetchone()


def test_higher_revision_replaces_lower_revision(client) -> None:
    r1 = client.post(
        "/events",
        json=_upsert_payload("evt-1", revision=1, excerpt="Payment terms: net 30 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "applied"

    r2 = client.post(
        "/events",
        json=_upsert_payload("evt-2", revision=3, excerpt="Payment terms: net 45 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "applied"

    doc = _fetch_document("alder", "terms-01")
    assert doc is not None
    assert doc["latest_revision"] == 3
    assert doc["excerpt"] == "Payment terms: net 45 days."


def test_stale_revision_does_not_replace_current_revision(client) -> None:
    client.post(
        "/events",
        json=_upsert_payload("evt-1", revision=3, excerpt="Payment terms: net 45 days."),
        headers=auth_headers("alder_feed"),
    )

    r_stale = client.post(
        "/events",
        json=_upsert_payload("evt-2", revision=2, excerpt="Payment terms: net 60 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r_stale.status_code == 200
    assert r_stale.json()["status"] == "stale"

    doc = _fetch_document("alder", "terms-01")
    assert doc is not None
    assert doc["latest_revision"] == 3
    assert doc["excerpt"] == "Payment terms: net 45 days."


def test_withdrawal_prevents_restoration_by_stale_updates(client) -> None:
    r_withdraw = client.post(
        "/events",
        json={
            "event_id": "evt-w",
            "document_id": "terms-03",
            "revision": 4,
            "operation": "withdraw",
        },
        headers=auth_headers("alder_feed"),
    )
    assert r_withdraw.status_code == 200
    assert r_withdraw.json()["status"] == "applied"

    r_stale_upsert = client.post(
        "/events",
        json=_upsert_payload(
            "evt-u",
            document_id="terms-03",
            revision=3,
            supplier="Finch Metals",
            excerpt="Payment terms: net 60 days.",
        ),
        headers=auth_headers("alder_feed"),
    )
    assert r_stale_upsert.status_code == 200
    assert r_stale_upsert.json()["status"] == "stale"

    doc = _fetch_document("alder", "terms-03")
    assert doc is not None
    assert doc["latest_revision"] == 4
    assert doc["is_withdrawn"] is True
    assert doc["operation"] == "withdraw"


def test_higher_revision_can_restore_withdrawn_document(client) -> None:
    client.post(
        "/events",
        json={
            "event_id": "evt-w",
            "document_id": "terms-03",
            "revision": 4,
            "operation": "withdraw",
        },
        headers=auth_headers("alder_feed"),
    )

    r_restore = client.post(
        "/events",
        json=_upsert_payload(
            "evt-r",
            document_id="terms-03",
            revision=5,
            supplier="Finch Metals",
            excerpt="Payment terms: net 15 days.",
        ),
        headers=auth_headers("alder_feed"),
    )
    assert r_restore.status_code == 200
    assert r_restore.json()["status"] == "applied"

    ans = client.post(
        "/answers",
        json={"supplier": "Finch Metals", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert ans.status_code == 200
    assert ans.json()["status"] == "answered"
    assert ans.json()["net_days"] == 15


def test_exact_retry_ignores_json_key_order(client) -> None:
    payload = _upsert_payload("evt-retry", revision=1)
    r1 = client.post("/events", json=payload, headers=auth_headers("alder_feed"))
    assert r1.status_code == 200
    assert r1.json()["status"] == "applied"

    reordered = {k: payload[k] for k in reversed(list(payload.keys()))}
    r2 = client.post(
        "/events",
        content=json.dumps(reordered),
        headers={**auth_headers("alder_feed"), "Content-Type": "application/json"},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "retry"

    with psycopg.connect(get_test_db_url(), row_factory=dict_row) as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM ingest_events").fetchone()["c"]
        assert count == 1


def test_changed_event_payload_returns_409(client) -> None:
    client.post(
        "/events",
        json=_upsert_payload("evt-same", revision=1, excerpt="Payment terms: net 30 days."),
        headers=auth_headers("alder_feed"),
    )

    r_conflict = client.post(
        "/events",
        json=_upsert_payload("evt-same", revision=1, excerpt="Payment terms: net 45 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r_conflict.status_code == 409

    doc = _fetch_document("alder", "terms-01")
    assert doc is not None
    assert doc["excerpt"] == "Payment terms: net 30 days."


def test_duplicate_revision_succeeds(client) -> None:
    client.post(
        "/events",
        json=_upsert_payload("evt-a", revision=2, excerpt="Payment terms: net 60 days."),
        headers=auth_headers("alder_feed"),
    )
    r_dup = client.post(
        "/events",
        json=_upsert_payload("evt-b", revision=2, excerpt="Payment terms: net 60 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "duplicate_revision"


def test_conflicting_revision_returns_409_even_when_stale(client) -> None:
    client.post(
        "/events",
        json=_upsert_payload(
            "evt-3", revision=3, visibility="finance", excerpt="Payment terms: net 45 days."
        ),
        headers=auth_headers("alder_feed"),
    )
    r_stale = client.post(
        "/events",
        json=_upsert_payload("evt-2a", revision=2, excerpt="Payment terms: net 60 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r_stale.status_code == 200
    assert r_stale.json()["status"] == "stale"

    r_conflict = client.post(
        "/events",
        json=_upsert_payload("evt-2b", revision=2, excerpt="Payment terms: net 61 days."),
        headers=auth_headers("alder_feed"),
    )
    assert r_conflict.status_code == 409


def test_malformed_requests_return_4xx_without_changing_state(client) -> None:
    r_unknown = client.post(
        "/events",
        json={**_upsert_payload("evt-bad1"), "company_id": "birch"},
        headers=auth_headers("alder_feed"),
    )
    assert 400 <= r_unknown.status_code < 500

    r_bad_withdraw = client.post(
        "/events",
        json={
            "event_id": "evt-bad2",
            "document_id": "terms-01",
            "revision": 1,
            "operation": "withdraw",
            "supplier": "Kite Bearings",
        },
        headers=auth_headers("alder_feed"),
    )
    assert 400 <= r_bad_withdraw.status_code < 500

    r_missing = client.post(
        "/events",
        json={
            "event_id": "evt-bad3",
            "document_id": "terms-01",
            "revision": 1,
            "operation": "upsert",
            "supplier": "Kite Bearings",
            "visibility": "operations",
        },
        headers=auth_headers("alder_feed"),
    )
    assert 400 <= r_missing.status_code < 500

    with psycopg.connect(get_test_db_url(), row_factory=dict_row) as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) AS c FROM ingest_events").fetchone()["c"] == 0
