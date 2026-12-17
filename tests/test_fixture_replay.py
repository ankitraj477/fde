import json
from pathlib import Path

from tests.conftest import auth_headers


def test_full_events_jsonl_replay_and_answers(client) -> None:
    """Replay the supplied events.jsonl end-to-end and verify every expected outcome."""
    events_path = Path(__file__).resolve().parent.parent / "events.jsonl"
    lines = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    expected_outcomes = [
        (200, "applied"),
        (200, "applied"),
        (200, "applied"),
        (200, "stale"),
        (200, "retry"),
        (200, "duplicate_revision"),
        (200, "applied"),
        (200, "applied"),
        (200, "stale"),
        (200, "applied"),
        (200, "applied"),
        (409, None),
    ]

    assert len(lines) == len(expected_outcomes)

    for idx, (record, (exp_code, exp_status)) in enumerate(zip(lines, expected_outcomes), start=1):
        resp = client.post(
            "/events",
            json=record["event"],
            headers=auth_headers(record["feed"]),
        )
        assert resp.status_code == exp_code, f"Line {idx} failed: {resp.text}"
        if exp_status is not None:
            assert resp.json()["status"] == exp_status, f"Line {idx} status mismatch"

    r_alder_ops = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_ops"),
    )
    assert r_alder_ops.json() == {
        "status": "answered",
        "supplier": "Kite Bearings",
        "net_days": 30,
        "citations": [
            {
                "document_id": "terms-02",
                "revision": 1,
                "line": "Payment terms: net 30 days.",
            }
        ],
    }

    r_alder_fin = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("alder_finance"),
    )
    assert r_alder_fin.json() == {
        "status": "conflicting_evidence",
        "supplier": "Kite Bearings",
        "citations": [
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
        ],
    }

    r_birch_ops = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_headers("birch_ops"),
    )
    assert r_birch_ops.json()["status"] == "answered"
    assert r_birch_ops.json()["net_days"] == 90

    for supplier in ("Finch Metals", "Cedar Components", "Wren Plastics"):
        resp = client.post(
            "/answers",
            json={"supplier": supplier, "question": "What are the payment terms?"},
            headers=auth_headers("alder_ops"),
        )
        assert resp.json()["status"] == "insufficient_evidence"

    r_wren_fin = client.post(
        "/answers",
        json={"supplier": "Wren Plastics", "question": "What are the payment terms?"},
        headers=auth_headers("alder_finance"),
    )
    assert r_wren_fin.json()["status"] == "answered"
    assert r_wren_fin.json()["net_days"] == 75
