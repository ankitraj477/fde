from tests.conftest import auth_headers


def test_company_isolation(client) -> None:
    r_alder = client.post(
        "/events",
        json={
            "event_id": "evt-001",
            "document_id": "terms-01",
            "revision": 1,
            "operation": "upsert",
            "supplier": "Kite Bearings",
            "visibility": "operations",
            "excerpt": "Payment terms: net 30 days.",
        },
        headers=auth_headers("alder_feed"),
    )
    assert r_alder.status_code == 200
    assert r_alder.json()["status"] == "applied"

    r_birch = client.post(
        "/events",
        json={
            "event_id": "evt-001",
            "document_id": "terms-01",
            "revision": 1,
            "operation": "upsert",
            "supplier": "Kite Bearings",
            "visibility": "operations",
            "excerpt": "Payment terms: net 90 days.",
        },
        headers=auth_headers("birch_feed"),
    )
    assert r_birch.status_code == 200
    assert r_birch.json()["status"] == "applied"

    alder_ans = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert alder_ans.status_code == 200
    assert alder_ans.json()["net_days"] == 30

    birch_ans = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("birch_ops"),
    )
    assert birch_ans.status_code == 200
    assert birch_ans.json()["net_days"] == 90


def test_reader_cannot_ingest_events_and_feed_cannot_query_answers(client) -> None:
    payload = {
        "event_id": "evt-unauth",
        "document_id": "terms-01",
        "revision": 1,
        "operation": "upsert",
        "supplier": "Kite Bearings",
        "visibility": "operations",
        "excerpt": "Payment terms: net 30 days.",
    }

    for reader in ("alder_ops", "alder_finance", "birch_ops", "birch_finance"):
        r = client.post("/events", json=payload, headers=auth_headers(reader))
        assert r.status_code == 403

    r_feed_answer = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_feed"),
    )
    assert r_feed_answer.status_code == 403


def test_missing_or_invalid_token_returns_401(client) -> None:
    r_no_auth = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
    )
    assert r_no_auth.status_code == 401

    r_bad_auth = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers={"Authorization": "Bearer totally-wrong-token"},
    )
    assert r_bad_auth.status_code == 401
