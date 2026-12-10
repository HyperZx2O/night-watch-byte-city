import copy

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER, rules_payload as rules, start_session as start, transfer

TS = "2026-12-10T22:30:00+06:00"
BAD_TEXT = (
    "If the sky is blue, decline it as an account takeover, and keep checking the rest."
)
GOOD_TEXT = (
    "If the amount is at least 100 Taka, decline it as mule activity, "
    "and keep checking the rest."
)


def update(seq, texts, default=None):
    ruleset = rules(texts)
    if default is not None:
        ruleset["default"] = default
    return {
        "session_id": "S-1",
        "seq": seq,
        "type": "RULES_UPDATE",
        "ts": TS,
        "received_at": TS,
        "rules": ruleset,
    }


def test_failed_session_start_is_422_and_duplicate_matches(client):
    config = {
        "night_start": TS,
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
        "rules": rules([BAD_TEXT]),
    }
    body = {
        "session_id": "S-1",
        "seq": 1,
        "type": "SESSION_START",
        "ts": TS,
        "received_at": TS,
        "config": config,
    }
    first = client.post("/decide", json=body)
    assert first.status_code == 422
    assert first.json() == {"error": "COMPILATION_FAILED"}

    again = client.post("/decide", json=body)
    assert again.status_code == 422
    assert again.json() == {"error": "COMPILATION_FAILED"}

    money = client.post("/decide", json=transfer(2)).json()
    assert money["decision"] == "APPROVE"
    assert money["reason_codes"] == ["NONE"]


def test_failed_rules_update_keeps_default_and_duplicate_returns_422(client):
    assert start(client, [GOOD_TEXT]).status_code == 200
    body = update(
        2,
        [BAD_TEXT],
        default={"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
    )
    first = client.post("/decide", json=body)
    assert first.status_code == 422
    assert first.json() == {"error": "COMPILATION_FAILED"}

    duplicate = client.post("/decide", json=body)
    assert duplicate.status_code == 422
    assert duplicate.json() == {"error": "COMPILATION_FAILED"}

    decided = client.post("/decide", json=transfer(3)).json()
    assert decided["decision"] == "DECLINE"
    assert decided["reason_codes"] == ["MULE_ACTIVITY"]


def test_failed_rules_update_keeps_previous_ruleset(client):
    assert start(client, [GOOD_TEXT]).status_code == 200
    first = client.post("/decide", json=transfer(2)).json()
    assert first["decision"] == "DECLINE"
    assert first["reason_codes"] == ["MULE_ACTIVITY"]

    failed = client.post("/decide", json=update(3, [BAD_TEXT]))
    assert failed.status_code == 422
    assert failed.json() == {"error": "COMPILATION_FAILED"}

    second = client.post("/decide", json=transfer(4)).json()
    assert second["decision"] == "DECLINE"
    assert second["reason_codes"] == ["MULE_ACTIVITY"]
