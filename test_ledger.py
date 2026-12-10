import copy
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import main
from main import _sessions, app
from conftest import CUSTOMER, salary, start_session as start, transfer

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
DEFAULT_VERDICT = {
    "decision": "APPROVE",
    "reason": "NONE",
    "matched_rules": [],
    "freeze": False,
}


@pytest.fixture
def real_evaluate_rules():
    original = main.evaluate_rules
    yield original
    main.evaluate_rules = original


def test_salary_credit_raises_balance(client):
    start(client)
    response = client.post("/decide", json=salary(2, 5000))
    body = response.json()
    assert response.status_code == 200
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["balance_after"] == 85000
    assert isinstance(body["explanation"], str)


def test_approved_transfer_debits_balance(client):
    start(client)
    response = client.post("/decide", json=transfer(2, 15000))
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 65000
    assert body["actions"] == []


def test_transfer_over_balance_is_insufficient_funds(client):
    start(client)
    response = client.post("/decide", json=transfer(2, 90000))
    body = response.json()
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["balance_after"] == 80000
    assert body["actions"] == []


def test_frozen_account_declines_money_out_but_credits_money_in(
    client, monkeypatch
):
    start(client)

    def freeze_seq_2(session, body):
        if body["seq"] == 2:
            return {
                "decision": "DECLINE",
                "reason": "ACCOUNT_TAKEOVER",
                "matched_rules": ["T-FREEZE"],
                "freeze": True,
            }
        return dict(DEFAULT_VERDICT)

    monkeypatch.setattr(main, "evaluate_rules", freeze_seq_2)

    frozen = client.post("/decide", json=transfer(2, 1000)).json()
    assert frozen["decision"] == "DECLINE"
    assert frozen["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert frozen["actions"] == [{"type": "FREEZE", "account_id": "A-113"}]
    assert frozen["balance_after"] == 80000

    blocked = client.post("/decide", json=transfer(3, 1000)).json()
    assert blocked["decision"] == "DECLINE"
    assert blocked["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert blocked["balance_after"] == 80000

    credited = client.post("/decide", json=salary(4, 5000)).json()
    assert credited["decision"] == "APPROVE"
    assert credited["balance_after"] == 85000


def test_hold_reserves_and_second_hold_in_same_hour_exceeds_capacity(
    client, monkeypatch
):
    start(client, hold_capacity=1)

    def always_hold(session, body):
        return {
            "decision": "HOLD",
            "reason": "ACCOUNT_TAKEOVER",
            "matched_rules": ["T-HOLD"],
            "freeze": False,
        }

    monkeypatch.setattr(main, "evaluate_rules", always_hold)

    first = client.post("/decide", json=transfer(2, 1000)).json()
    assert first["decision"] == "HOLD"
    assert first["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert first["balance_after"] == 79000

    second = client.post("/decide", json=transfer(3, 1000)).json()
    assert second["decision"] == "APPROVE"
    assert second["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert second["balance_after"] == 78000


def test_duplicate_money_event_does_not_debit_twice(client):
    start(client)
    first = client.post("/decide", json=transfer(2, 15000)).json()
    again = client.post("/decide", json=transfer(2, 15000)).json()
    assert first == again

    next_tx = client.post("/decide", json=transfer(3, 1000)).json()
    assert next_tx["balance_after"] == 64000


def test_out_of_order_money_events_debit_in_seq_order(client):
    start(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_3 = pool.submit(
            lambda: client.post("/decide", json=transfer(3, 10000))
        )
        time.sleep(0.05)
        response_2 = client.post("/decide", json=transfer(2, 15000)).json()
        response_3 = future_3.result(timeout=5).json()

    assert response_2["balance_after"] == 65000
    assert response_3["balance_after"] == 55000
    assert response_3["decision"] == "APPROVE"