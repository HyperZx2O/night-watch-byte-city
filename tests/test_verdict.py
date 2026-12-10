import copy

import pytest
from fastapi.testclient import TestClient

import main
from main import _sessions, app
from conftest import CUSTOMER, rules_payload as rules, salary, start_session as start, transfer, verdict

TS = "2026-12-10T22:30:00+06:00"
COUNTERPARTY = {
    "account_id": "X-771",
    "bank": "Eastern Bank",
    "name": "Rakib Traders",
    "first_seen": None,
}
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def hold_evaluator(session, body):
    if body["seq"] == 2:
        return {
            "decision": "HOLD",
            "reason": "ACCOUNT_TAKEOVER",
            "matched_rules": ["T-HOLD"],
            "freeze": False,
        }
    return {
        "decision": "APPROVE",
        "reason": "NONE",
        "matched_rules": [],
        "freeze": False,
    }


def test_fraud_releases_reserved_amount(client, monkeypatch):
    start(client)
    monkeypatch.setattr(main, "evaluate_rules", hold_evaluator)
    held = client.post("/decide", json=transfer(2)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 79000

    released = client.post("/decide", json=verdict(3, 2, "FRAUD"))
    assert released.status_code == 200
    assert released.json() == ACK
    session = _sessions["S-1"]
    assert session["reserved"]["A-113"] == 0
    assert session["balances"]["A-113"] == 80000
    assert session["holds"][2]["status"] == "released"


def test_legit_captures_reserved_amount(client, monkeypatch):
    start(client)
    monkeypatch.setattr(main, "evaluate_rules", hold_evaluator)
    client.post("/decide", json=transfer(2))

    captured = client.post("/decide", json=verdict(3, 2, "LEGIT"))
    assert captured.status_code == 200
    assert captured.json() == ACK
    session = _sessions["S-1"]
    assert session["reserved"]["A-113"] == 0
    assert session["balances"]["A-113"] == 79000
    assert session["holds"][2]["status"] == "captured"


def test_fraud_verdict_marks_payee_as_confirmed_fraud(client):
    start(
        client,
        [
            "If the payee is a confirmed fraudster, decline it as account takeover, "
            "and keep checking the rest."
        ],
    )
    approved = client.post("/decide", json=transfer(2)).json()
    assert approved["decision"] == "APPROVE"

    marked = client.post("/decide", json=verdict(3, 2, "FRAUD"))
    assert marked.json() == ACK

    next_txn = client.post("/decide", json=transfer(4)).json()
    assert next_txn["decision"] == "DECLINE"
    assert next_txn["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert next_txn["facts"]["counterparty.confirmed_fraud"] is True
