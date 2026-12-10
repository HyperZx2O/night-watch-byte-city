"""counterparty.confirmed_fraud through the real compiler and /decide only.

No monkeypatching: SESSION_START carries one enabled rule, compiled by the
real compiler in store_response. The ruleset default is HOLD so the first
transfer (before any verdict) is held; the verdict then marks the payee.
"""

import copy

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER, transfer

TS = "2026-12-10T22:30:00+06:00"
RULE_ID = "T-CONFIRMED-FRAUD"
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def test_confirmed_fraud_rule_matches_real_transfer_after_fraud_verdict(client):
    config = {
        "night_start": TS,
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
        "rules": {
            "version": "T",
            "default": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
            "rules": [
                {
                    "id": RULE_ID,
                    "priority": 10,
                    "enabled": True,
                    "text": (
                        "If the counterparty is confirmed fraud, hold it as "
                        "account takeover, and keep checking the rest."
                    ),
                }
            ],
        },
    }
    started = client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 1,
            "type": "SESSION_START",
            "ts": TS,
            "received_at": TS,
            "config": config,
        },
    )
    assert started.status_code == 200, started.text
    assert started.json() == ACK

    held = client.post("/decide", json=transfer(2))
    assert held.status_code == 200, held.text
    assert held.json()["decision"] == "HOLD"
    assert held.json()["matched_rules"] == []
    assert held.json()["facts"]["counterparty.confirmed_fraud"] is False

    verdict = client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 3,
            "type": "ANALYST_VERDICT",
            "ts": TS,
            "received_at": TS,
            "ref_seq": 2,
            "verdict": "FRAUD",
        },
    )
    assert verdict.status_code == 200, verdict.text
    assert verdict.json() == ACK

    later = client.post("/decide", json=transfer(4))
    assert later.status_code == 200, later.text
    body = later.json()
    assert RULE_ID in body["matched_rules"]
    assert body["facts"]["counterparty.confirmed_fraud"] is True
