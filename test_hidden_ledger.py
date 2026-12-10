"""Hidden-night ledger edges, exercised only through the public /decide API.

HOLD/freeze outcomes come from real compiled rules, not monkeypatching.
"""

import copy

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER, rules_payload, salary, start_session as start, transfer, verdict

TS = "2026-12-10T22:30:00+06:00"
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}
HOLD_5000 = (
    "If the amount is at least 5000 Taka, hold it for the analysts as "
    "an account takeover, and keep checking the rest."
)
HOLD_1000 = (
    "If the amount is at least 1000 Taka, hold it for the analysts as "
    "an account takeover, and keep checking the rest."
)
FREEZE_6000 = (
    "If the amount is at least 6000 Taka, decline it as mule activity "
    "and freeze the account, and don't check any further rules."
)


def test_item11_exact_balance_transfer_approves_to_zero(client):
    start(client)
    response = client.post("/decide", json=transfer(2, 80000)).json()
    assert response["decision"] == "APPROVE"
    assert response["reason_codes"] == ["NONE"]
    assert response["balance_after"] == 0


def test_item12_transfer_above_available_after_hold_is_insufficient_funds(client):
    start(client, [HOLD_5000])
    held = client.post("/decide", json=transfer(2, 5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    declined = client.post("/decide", json=transfer(3, 76000)).json()
    assert declined["decision"] == "DECLINE"
    assert declined["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert declined["balance_after"] == 75000


def test_item13_fraud_verdict_releases_hold_then_credit(client):
    start(client, [HOLD_5000])
    held = client.post("/decide", json=transfer(2, 5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    assert client.post("/decide", json=verdict(3, 2, "FRAUD")).json() == ACK

    credited = client.post("/decide", json=salary(4, 1234)).json()
    assert credited["decision"] == "APPROVE"
    assert credited["balance_after"] == 81234


def test_item14_fraud_verdict_on_declined_seq_has_no_money_effect(client):
    start(client)
    declined = client.post("/decide", json=transfer(2, 90000)).json()
    assert declined["decision"] == "DECLINE"
    assert declined["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert declined["balance_after"] == 80000

    assert client.post("/decide", json=verdict(3, 2, "FRAUD")).json() == ACK

    credited = client.post("/decide", json=salary(4, 1)).json()
    assert credited["balance_after"] == 80001


def test_item15_verdict_with_future_ref_seq_is_harmless_ack(client):
    start(client)
    response = client.post("/decide", json=verdict(2, 99, "FRAUD"))
    assert response.status_code == 200, response.text
    assert response.json() == ACK

    credited = client.post("/decide", json=salary(3, 1)).json()
    assert credited["balance_after"] == 80001


def test_item16_second_verdict_on_same_hold_has_no_effect(client):
    start(client, [HOLD_5000])
    held = client.post("/decide", json=transfer(2, 5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    assert client.post("/decide", json=verdict(3, 2, "FRAUD")).json() == ACK
    # Second verdict (even a different one) must not capture/release again.
    assert client.post("/decide", json=verdict(4, 2, "LEGIT")).json() == ACK

    credited = client.post("/decide", json=salary(5, 1)).json()
    assert credited["balance_after"] == 80001


def test_item17_fraud_verdict_releases_pre_freeze_hold(client):
    start(client, [FREEZE_6000, HOLD_5000])
    held = client.post("/decide", json=transfer(2, 5000)).json()
    assert held["decision"] == "HOLD"
    assert held["balance_after"] == 75000

    frozen = client.post("/decide", json=transfer(3, 6000)).json()
    assert frozen["decision"] == "DECLINE"
    assert frozen["actions"] == [{"type": "FREEZE", "account_id": "A-113"}]
    assert frozen["balance_after"] == 75000

    assert client.post("/decide", json=verdict(4, 2, "FRAUD")).json() == ACK

    credited = client.post("/decide", json=salary(5, 1)).json()
    assert credited["decision"] == "APPROVE"
    assert credited["balance_after"] == 80001


def test_item19_capacity_exceeded_approve_debits_not_reserves(client):
    start(client, [HOLD_1000], hold_capacity=1)
    first = client.post(
        "/decide", json=transfer(2, 1000, ts="2026-12-10T23:10:00+06:00")
    ).json()
    assert first["decision"] == "HOLD"
    assert first["balance_after"] == 79000

    second = client.post(
        "/decide", json=transfer(3, 1000, ts="2026-12-10T23:20:00+06:00")
    ).json()
    assert second["decision"] == "APPROVE"
    assert second["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert second["balance_after"] == 78000

    # If seq 3 had been reserved rather than debited, this FRAUD verdict
    # would release it and the next credit would land on 79001, not 78001.
    assert client.post("/decide", json=verdict(4, 3, "FRAUD")).json() == ACK
    credited = client.post("/decide", json=salary(5, 1)).json()
    assert credited["balance_after"] == 78001
