from tests.conftest import auth_headers


def _post_upsert(
    client,
    feed: str,
    event_id: str,
    document_id: str,
    revision: int,
    supplier: str,
    visibility: str,
    excerpt: str,
) -> None:
    resp = client.post(
        "/events",
        json={
            "event_id": event_id,
            "document_id": document_id,
            "revision": revision,
            "operation": "upsert",
            "supplier": supplier,
            "visibility": visibility,
            "excerpt": excerpt,
        },
        headers=auth_headers(feed),
    )
    assert resp.status_code == 200


def test_operations_cannot_access_finance_docs_and_never_falls_back(client) -> None:
    _post_upsert(
        client,
        "alder_feed",
        "evt-1",
        "terms-01",
        1,
        "Kite Bearings",
        "operations",
        "Payment terms: net 30 days.",
    )
    _post_upsert(
        client,
        "alder_feed",
        "evt-2",
        "terms-01",
        3,
        "Kite Bearings",
        "finance",
        "Payment terms: net 45 days.",
    )

    resp = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "insufficient_evidence"
    assert "net_days" not in body
    assert body["citations"] == []


def test_finance_can_access_both_visibilities(client) -> None:
    _post_upsert(
        client,
        "alder_feed",
        "evt-1",
        "terms-01",
        1,
        "Kite Bearings",
        "operations",
        "Payment terms: net 45 days.",
    )
    _post_upsert(
        client,
        "alder_feed",
        "evt-2",
        "terms-02",
        2,
        "Kite Bearings",
        "finance",
        "Payment terms: net 45 days.",
    )

    resp = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_finance"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "answered"
    assert body["net_days"] == 45
    assert len(body["citations"]) == 2


def test_conflicting_payment_terms_returns_no_net_days(client) -> None:
    _post_upsert(
        client,
        "alder_feed",
        "evt-1",
        "terms-01",
        3,
        "Kite Bearings",
        "finance",
        "Alder confidential amendment.\nPayment terms: net 45 days.",
    )
    _post_upsert(
        client,
        "alder_feed",
        "evt-2",
        "terms-02",
        1,
        "Kite Bearings",
        "operations",
        "Alder alternate schedule.\nPayment terms: net 30 days.",
    )

    resp = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_finance"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "conflicting_evidence"
    assert "net_days" not in body
    assert body["citations"] == [
        {
            "document_id": "terms-01",
            "revision": 3,
            "line": "Payment terms: net 45 days.",
        },
        {
            "document_id": "terms-02",
            "revision": 1,
            "line": "Payment terms: net 30 days.",
        },
    ]


def test_insufficient_evidence_for_non_matching_prose_and_withdrawn_doc(client) -> None:
    _post_upsert(
        client,
        "alder_feed",
        "evt-1",
        "terms-04",
        1,
        "Cedar Components",
        "operations",
        "A review was requested 10 days ago. Payment terms will be confirmed later.",
    )

    resp = client.post(
        "/answers",
        json={"supplier": "Cedar Components", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "insufficient_evidence"
    assert body["citations"] == []
    assert "net_days" not in body

    _post_upsert(
        client,
        "alder_feed",
        "evt-2",
        "terms-05",
        1,
        "Oak Supplies",
        "operations",
        "Payment terms: net 30 days.",
    )
    w = client.post(
        "/events",
        json={
            "event_id": "evt-3",
            "document_id": "terms-05",
            "revision": 2,
            "operation": "withdraw",
        },
        headers=auth_headers("alder_feed"),
    )
    assert w.status_code == 200

    resp_w = client.post(
        "/answers",
        json={"supplier": "Oak Supplies", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert resp_w.status_code == 200
    assert resp_w.json()["status"] == "insufficient_evidence"


def test_wrong_supplier_and_case_whitespace_normalization(client) -> None:
    _post_upsert(
        client,
        "alder_feed",
        "evt-1",
        "terms-01",
        1,
        "Kite Bearings",
        "operations",
        "Payment terms: net 30 days.",
    )

    ok = client.post(
        "/answers",
        json={
            "supplier": "  kite bearings  ",
            "question": "  what are the PAYMENT terms? ",
        },
        headers=auth_headers("alder_ops"),
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "answered"
    assert ok.json()["net_days"] == 30

    missing = client.post(
        "/answers",
        json={"supplier": "Unknown Supplier", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert missing.status_code == 200
    assert missing.json() == {
        "status": "insufficient_evidence",
        "supplier": "Unknown Supplier",
        "citations": [],
    }

    bad_q = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "Who is the CEO?"},
        headers=auth_headers("alder_ops"),
    )
    assert 400 <= bad_q.status_code < 500
