import copy

import pytest
from fastapi.testclient import TestClient

import main
from main import _sessions, app
from conftest import CUSTOMER, start_session as start, transfer

TS = "2026-12-10T22:30:00+06:00"
COUNTERPARTY = {
    "account_id": "X-771",
    "bank": "Eastern Bank",
    "name": "Rakib Traders",
    "first_seen": None,
}


def always_hold(session, body):
    return {
        "decision": "HOLD",
        "reason": "ACCOUNT_TAKEOVER",
        "matched_rules": ["T-HOLD"],
        "freeze": False,
    }


def test_hold_capacity_is_per_hour_and_resets_next_day(client, monkeypatch):
    start(client, hold_capacity=1)
    monkeypatch.setattr(main, "evaluate_rules", always_hold)

    first = client.post(
        "/decide", json=transfer(2, ts="2026-12-10T23:10:00+06:00")
    ).json()
    assert first["decision"] == "HOLD"
    assert first["balance_after"] == 79000

    second = client.post(
        "/decide", json=transfer(3, ts="2026-12-10T23:50:00+06:00")
    ).json()
    assert second["decision"] == "APPROVE"
    assert second["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert second["matched_rules"] == ["T-HOLD"]
    assert second["balance_after"] == 78000

    next_day = client.post(
        "/decide", json=transfer(4, ts="2026-12-11T00:05:00+06:00")
    ).json()
    assert next_day["decision"] == "HOLD"
    assert next_day["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert next_day["balance_after"] == 77000
