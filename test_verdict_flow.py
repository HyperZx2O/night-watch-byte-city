import copy

import pytest
from fastapi.testclient import TestClient

import main
from main import _sessions, app
from conftest import CUSTOMER, rules_payload, salary, start_session, transfer, verdict

TS = "2026-12-10T22:30:00+06:00"
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}
HOLD_BIG = (
    "If the amount is at least 5000 Taka, hold it for the analysts as "
    "an account takeover, and keep checking the rest."
)
CONFIRMED_DECLINE = (
    "If the payee is a confirmed fraudster, decline it as account takeover, "
    "and keep checking the rest."
)


def start(client, texts=()):
    return start_session(client, texts, accounts=[
        {"account_id": "A-113", "customer_id": "C-113", "balance": 80000},
        {"account_id": "A-114", "customer_id": "C-114", "balance": 20000},
    ])


def test_fraud_verdict_releases_held_reservation(client):
    start(client, [HOLD_BIG])
    held = client.post("/decide", json=transfer(2, amount=5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    released = client.post("/decide", json=verdict(3, 2, "FRAUD"))
    assert released.status_code == 200
    assert released.json() == ACK

    credited = client.post("/decide", json=salary(4, 1)).json()
    assert credited["decision"] == "APPROVE"
    assert credited["balance_after"] == 80001


def test_fraud_verdict_makes_counterparty_confirmed_fraud_visible(client):
    start(client, [HOLD_BIG, CONFIRMED_DECLINE])
    held = client.post("/decide", json=transfer(2, amount=5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    assert client.post("/decide", json=verdict(3, 2, "FRAUD")).json() == ACK

    later = client.post("/decide", json=transfer(4, amount=1000)).json()
    assert later["facts"]["counterparty.confirmed_fraud"] is True
    assert later["decision"] == "DECLINE"
    assert later["reason_codes"] == ["ACCOUNT_TAKEOVER"]


def test_legit_verdict_credits_internal_payee_only_after_capture(client):
    start(client, [HOLD_BIG])
    held = client.post(
        "/decide", json=transfer(2, amount=5000, payee="A-114", rail="INTERNAL")
    ).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    before = client.post("/decide", json=salary(3, 1, account="A-114")).json()
    assert before["balance_after"] == 20001

    assert client.post("/decide", json=verdict(4, 2, "LEGIT")).json() == ACK

    after = client.post("/decide", json=salary(5, 1, account="A-114")).json()
    assert after["balance_after"] == 25002


def test_approved_internal_transfer_credits_payee_immediately(client):
    start(client)
    sent = client.post(
        "/decide", json=transfer(2, amount=5000, payee="A-114", rail="INTERNAL")
    ).json()
    assert sent["decision"] == "APPROVE"
    assert sent["balance_after"] == 75000

    credited = client.post("/decide", json=salary(3, 1, account="A-114")).json()
    assert credited["balance_after"] == 25001


def test_freeze_blocks_later_money_out_but_not_money_in(client, monkeypatch):
    start(client)

    def freeze_seq_2(session, body):
        if body["seq"] == 2:
            return {
                "decision": "DECLINE",
                "reason": "ACCOUNT_TAKEOVER",
                "matched_rules": ["T-FREEZE"],
                "freeze": True,
            }
        return {
            "decision": "APPROVE",
            "reason": "NONE",
            "matched_rules": [],
            "freeze": False,
        }

    monkeypatch.setattr(main, "evaluate_rules", freeze_seq_2)

    frozen = client.post("/decide", json=transfer(2)).json()
    assert frozen["decision"] == "DECLINE"
    assert frozen["actions"] == [{"type": "FREEZE", "account_id": "A-113"}]
    assert frozen["balance_after"] == 80000

    blocked = client.post("/decide", json=transfer(3)).json()
    assert blocked["decision"] == "DECLINE"
    assert blocked["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert blocked["balance_after"] == 80000

    credited = client.post("/decide", json=salary(4, 5000)).json()
    assert credited["decision"] == "APPROVE"
    assert credited["balance_after"] == 85000
