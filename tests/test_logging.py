import json
import logging

from conftest import start_session, transfer


def decide_records(caplog):
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "decide"
    ]


def test_decide_request_logs_structured_summary_without_memo(client, caplog):
    assert start_session(client).status_code == 200
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="decide"):
        response = client.post(
            "/decide", json=transfer(2, amount=1000, memo="secret-memo-value")
        )
    assert response.status_code == 200

    records = decide_records(caplog)
    assert len(records) == 1
    record = records[0]
    assert record["path"] == "/decide"
    assert record["status"] == 200
    assert record["session_id"] == "S-1"
    assert record["seq"] == 2
    assert record["type"] == "TRANSFER"
    assert record["decision"] == "APPROVE"
    assert isinstance(record["duration_ms"], float)
    assert "secret-memo-value" not in json.dumps(records)


def test_decide_error_logs_error_code(client, caplog):
    assert start_session(client).status_code == 200
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="decide"):
        response = client.post("/decide", json=transfer(2, amount=0))
    assert response.status_code == 400

    records = decide_records(caplog)
    assert len(records) == 1
    assert records[0]["status"] == 400
    assert records[0]["error"] == "INVALID_FIELD"


def test_health_is_not_logged_as_decide(client, caplog):
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="decide"):
        assert client.get("/health").status_code == 200
    assert decide_records(caplog) == []
