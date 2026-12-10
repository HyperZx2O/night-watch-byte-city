"""Hidden-night time edges: hour buckets, window boundaries, calendar days."""

import copy
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from features import FEATURES
from main import _sessions, app
from conftest import CUSTOMER, start_session as start, transfer

TS = "2026-12-10T22:30:00+06:00"
BASE = datetime.fromisoformat("2026-12-10T23:00:00+06:00")
HOLD_1000 = (
    "If the amount is at least 1000 Taka, hold it for the analysts as "
    "an account takeover, and keep checking the rest."
)


def ev(seq, kind, at, **fields):
    body = {
        "seq": seq,
        "type": kind,
        "ts": at.isoformat(),
        "received_at": at.isoformat(),
    }
    body.update(fields)
    return body


def test_item18_holds_straddling_midnight_use_different_hour_buckets(client):
    start(client, texts=[HOLD_1000], hold_capacity=1)
    before_midnight = client.post(
        "/decide", json=transfer(2, ts="2026-12-10T23:59:59+06:00")
    ).json()
    after_midnight = client.post(
        "/decide", json=transfer(3, ts="2026-12-11T00:00:00+06:00")
    ).json()

    assert before_midnight["decision"] == "HOLD"
    assert before_midnight["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert before_midnight["balance_after"] == 79000
    assert after_midnight["decision"] == "HOLD"
    assert after_midnight["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert after_midnight["balance_after"] == 78000


def test_item29_failed_login_at_exactly_45_minutes_counts_one_second_earlier_does_not():
    customer = {"id": "C-1"}
    history = [
        ev(
            1,
            "LOGIN",
            BASE - timedelta(minutes=45),
            customer=customer,
            device_id="D-1",
            geo="Dhaka",
            success=False,
        ),
        ev(
            2,
            "LOGIN",
            BASE - timedelta(minutes=45, seconds=1),
            customer=customer,
            device_id="D-1",
            geo="Dhaka",
            success=False,
        ),
    ]
    event = ev(
        3,
        "TRANSFER",
        BASE,
        customer=customer,
        account_id="A-1",
        amount=100,
    )
    assert FEATURES["f.failed_logins_45m"](history, event, {}) == 1


def test_item30_minutes_since_floors_to_whole_minutes():
    customer = {"id": "C-1"}
    history = [
        ev(
            1,
            "SIM_SWAP",
            BASE - timedelta(minutes=14, seconds=59),
            customer=customer,
        )
    ]
    event = ev(
        2,
        "TRANSFER",
        BASE,
        customer=customer,
        account_id="A-1",
        amount=100,
    )
    assert FEATURES["f.mins_since_sim_swap"](history, event, {}) == 14


def test_item33_first_seen_days_uses_dhaka_calendar_date():
    event = {
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T00:30:00+06:00",
        "received_at": "2026-12-10T00:30:00+06:00",
        "customer": {"id": "C-1"},
        "account_id": "A-1",
        "amount": 100,
        "counterparty": {
            "account_id": "X-1",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": "2026-12-09",
        },
    }
    assert FEATURES["counterparty.first_seen_days"]([], event, {}) == 1
