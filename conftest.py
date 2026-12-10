import copy

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app

TS = "2026-12-10T22:30:00+06:00"
DELETE = object()
CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}
DEFAULT = {"decision": "APPROVE", "reason": "NONE"}
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


@pytest.fixture
def client():
    _sessions.clear()
    with TestClient(app) as test_client:
        yield test_client
    _sessions.clear()


@pytest.fixture
def api(client):
    return client


def rules_payload(texts=(), default=None):
    return {
        "version": "T",
        "default": default or copy.deepcopy(DEFAULT),
        "rules": [
            {
                "id": f"T-{index}",
                "priority": 10 + index,
                "enabled": True,
                "text": text,
            }
            for index, text in enumerate(texts)
        ],
    }


def start_session(
    client,
    texts=(),
    session_id="S-1",
    balance=80000,
    gap_ms=1500,
    hold_capacity=5,
    default=None,
    accounts=None,
    ts=TS,
):
    if accounts is None:
        accounts = [{"account_id": "A-113", "customer_id": "C-113", "balance": balance}]
    config = {
        "night_start": TS,
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": hold_capacity,
        "gap_timeout_ms": gap_ms,
        "accounts": accounts,
        "rules": rules_payload(texts, default),
    }
    return client.post(
        "/decide",
        json={
            "session_id": session_id,
            "seq": 1,
            "type": "SESSION_START",
            "ts": ts,
            "received_at": ts,
            "config": config,
        },
    )


def counterparty(
    payee="X-771", first_seen=None, bank="Eastern Bank", name="Rakib Traders"
):
    return {
        "account_id": payee,
        "bank": bank,
        "name": name,
        "first_seen": first_seen,
    }


def transfer(
    seq,
    amount=1000,
    session_id="S-1",
    account="A-113",
    payee="X-771",
    rail="NPSB",
    ts=TS,
    received_at=None,
    first_seen=None,
    memo=DELETE,
    **overrides,
):
    body = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": received_at or ts,
        "customer": copy.deepcopy(CUSTOMER),
        "account_id": account,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": counterparty(payee, first_seen),
    }
    if memo is not DELETE:
        body["memo"] = memo
    body.update(overrides)
    return body


def salary(seq, amount, account="A-113", session_id="S-1", ts=TS, **overrides):
    body = {
        "session_id": session_id,
        "seq": seq,
        "type": "SALARY_CREDIT",
        "ts": ts,
        "received_at": ts,
        "customer": copy.deepcopy(CUSTOMER),
        "account_id": account,
        "amount": amount,
        "source": "Acme",
    }
    body.update(overrides)
    return body


def verdict(seq, ref_seq, value, session_id="S-1", ts=TS):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "ANALYST_VERDICT",
        "ts": ts,
        "received_at": ts,
        "ref_seq": ref_seq,
        "verdict": value,
    }


def login(
    seq,
    session_id="S-1",
    success=True,
    geo="Dhaka",
    ts=TS,
    received_at=None,
    device_id="D-1",
    **overrides,
):
    body = {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": ts,
        "received_at": received_at or ts,
        "customer": copy.deepcopy(CUSTOMER),
        "device_id": device_id,
        "geo": geo,
        "success": success,
    }
    body.update(overrides)
    return body
