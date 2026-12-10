import copy

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER

TS = "2026-12-10T22:30:00+06:00"
DELETE = object()

COUNTERPARTY = {
    "account_id": "A-114",
    "bank": "Byte City",
    "name": "Rakib Traders",
    "first_seen": None,
}
BENEFICIARY = {
    "account_id": "A-114",
    "bank": "Byte City",
    "name": "Rakib Traders",
}
MERCHANT = {"id": "M-1", "category": "GROCERY", "country": "BD"}
RULES = {
    "version": "R-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [],
}
CONFIG = {
    "night_start": TS,
    "night_end": "2026-12-11T04:00:00+06:00",
    "hold_capacity_per_hour": 5,
    "gap_timeout_ms": 1500,
    "accounts": [
        {"account_id": "A-113", "customer_id": "C-113", "balance": 80000},
        {"account_id": "A-114", "customer_id": "C-114", "balance": 20000},
    ],
    "rules": RULES,
}

ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}

TYPE_FIELDS = {
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "CARD_TXN": (
        "customer",
        "account_id",
        "amount",
        "card_id",
        "merchant",
        "entry_mode",
    ),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "RULES_UPDATE": ("rules",),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "SESSION_END": (),
    "SIM_SWAP": ("customer",),
    "TRANSFER": (
        "customer",
        "account_id",
        "amount",
        "rail",
        "device_id",
        "geo",
        "counterparty",
    ),
}
TYPE_VALUES = {
    "ANALYST_VERDICT": {"ref_seq": 1, "verdict": "FRAUD"},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "BILL_PAY": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 100,
        "biller_category": "ELECTRICITY",
    },
    "CARD_TXN": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 500,
        "card_id": "C-01",
        "merchant": MERCHANT,
        "entry_mode": "ONLINE",
    },
    "DEVICE_CHANGE": {
        "customer": CUSTOMER,
        "old_device_id": "D-1",
        "new_device_id": "D-2",
    },
    "LOGIN": {
        "customer": CUSTOMER,
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": False,
    },
    "MFS_CASHOUT": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 1000,
        "agent_id": "AG-1",
        "geo": "Dhaka",
    },
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": "D-1", "method": "SMS_OTP"},
    "REMITTANCE_IN": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 20000,
        "source_country": "SA",
    },
    "RULES_UPDATE": {"rules": RULES},
    "SALARY_CREDIT": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 40000,
        "source": "Acme",
    },
    "SESSION_END": {},
    "SIM_SWAP": {"customer": CUSTOMER},
    "TRANSFER": {
        "customer": CUSTOMER,
        "account_id": "A-113",
        "amount": 15000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": COUNTERPARTY,
    },
}
BLOCK_KEYS = {
    "customer": tuple(CUSTOMER),
    "counterparty": tuple(COUNTERPARTY),
    "beneficiary": tuple(BENEFICIARY),
    "merchant": tuple(MERCHANT),
}
MONEY_TYPES = (
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
)


def event(**overrides):
    body = {
        "session_id": "S-1",
        "seq": 1,
        "type": "SESSION_START",
        "ts": TS,
        "received_at": TS,
        "config": copy.deepcopy(CONFIG),
    }
    body.update(overrides)
    return body


def type_event(kind, **overrides):
    body = {
        "session_id": "S-1",
        "seq": 2,
        "type": kind,
        "ts": TS,
        "received_at": TS,
        **copy.deepcopy(TYPE_VALUES[kind]),
    }
    body.update(overrides)
    return body


def set_path(body, path, value):
    parts = path.split(".")
    target = body
    for part in parts[:-1]:
        target = target[part]
    if value is DELETE:
        del target[parts[-1]]
    else:
        target[parts[-1]] = value
    return body


def required_cases():
    cases = []
    for kind, fields in TYPE_FIELDS.items():
        for field in fields:
            cases.append((kind, field))
            if field in BLOCK_KEYS:
                for key in BLOCK_KEYS[field]:
                    cases.append((kind, f"{field}.{key}"))
    return cases


def start_session(client):
    response = client.post("/decide", json=event())
    assert response.status_code == 200, response.text
    assert response.json() == ACK


@pytest.mark.parametrize("body", ["not json", "[1, 2]", '"a string"', "42", "null"])
def test_malformed_json(client, body):
    response = client.post(
        "/decide", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.parametrize(
    "bad",
    [
        {"session_id": None},
        {"session_id": ""},
        {"seq": None},
        {"type": None},
        {"ts": None},
        {"received_at": None},
        {"config": None},
    ],
)
def test_missing_envelope_or_config_field(client, bad):
    expected = "MISSING_FIELD" if next(iter(bad.values())) is None else "INVALID_FIELD"
    response = client.post("/decide", json=event(**bad))
    assert response.status_code == 400
    assert response.json() == {"error": expected}


@pytest.mark.parametrize(
    "bad",
    [
        {"session_id": 7},
        {"seq": True},
        {"seq": "1"},
        {"ts": "2026-12-10T23:00:00Z"},
        {"received_at": "2026-12-10 23:00:00+06:00"},
        {"config": []},
        {"config": dict(CONFIG, hold_capacity_per_hour="five")},
    ],
)
def test_invalid_envelope_or_config_field(client, bad):
    response = client.post("/decide", json=event(**bad))
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}


def test_unknown_type(client):
    response = client.post("/decide", json=event(type="NOPE"))
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_TYPE"}


def test_unknown_session(client):
    body = type_event("LOGIN", session_id="S-other")
    response = client.post("/decide", json=body)
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_SESSION"}


def test_payload_mismatch(client):
    start_session(client)
    response = client.post(
        "/decide", json=event(config=dict(CONFIG, gap_timeout_ms=999))
    )
    assert response.status_code == 409
    assert response.json() == {"error": "PAYLOAD_MISMATCH"}


def test_duplicate_returns_stored_response(client):
    start_session(client)
    response = client.post("/decide", json=event())
    assert response.status_code == 200
    assert response.json() == ACK
    assert len(_sessions["S-1"]["events"]) == 1


def test_duplicate_ignores_received_at(client):
    start_session(client)
    login = type_event("LOGIN")
    assert client.post("/decide", json=login).json() == ACK
    stored_hash = _sessions["S-1"]["events"][2]["payload_hash"]
    changed = dict(login, received_at="2027-01-01T00:00:00+06:00")
    assert client.post("/decide", json=changed).json() == ACK
    assert sorted(_sessions["S-1"]["events"]) == [1, 2]
    assert _sessions["S-1"]["events"][2]["payload_hash"] == stored_hash


def test_invalid_event_does_not_take_seq(client):
    start_session(client)
    bad = client.post("/decide", json=type_event("LOGIN", ts="bad"))
    assert bad.status_code == 400
    assert client.post("/decide", json=type_event("LOGIN")).json() == ACK
    assert sorted(_sessions["S-1"]["events"]) == [1, 2]


@pytest.mark.parametrize("kind,path", required_cases())
@pytest.mark.parametrize("mode", ["missing", "null"])
def test_required_fields(client, kind, path, mode):
    if mode == "null" and path == "counterparty.first_seen":
        pytest.skip("first_seen may be null")
    start_session(client)
    bad = set_path(type_event(kind), path, DELETE if mode == "missing" else None)
    response = client.post("/decide", json=bad)
    assert response.status_code == 400
    assert response.json() == {"error": "MISSING_FIELD"}
    assert sorted(_sessions["S-1"]["events"]) == [1]


@pytest.mark.parametrize(
    "kind,path,bad_value",
    [
        ("TRANSFER", "amount", 0),
        ("TRANSFER", "amount", -1),
        ("TRANSFER", "amount", True),
        ("TRANSFER", "amount", "100"),
        ("TRANSFER", "rail", "SWIFT"),
        ("TRANSFER", "rail", ["NPSB"]),
        ("TRANSFER", "account_id", 7),
        ("TRANSFER", "device_id", 7),
        ("TRANSFER", "geo", {}),
        ("TRANSFER", "counterparty.first_seen", "10-12-2026"),
        ("TRANSFER", "counterparty.first_seen", "2026-02-30"),
        ("TRANSFER", "counterparty.first_seen", 123),
        ("CARD_TXN", "entry_mode", "ATM"),
        ("CARD_TXN", "card_id", 7),
        ("CARD_TXN", "merchant.category", 7),
        ("BILL_PAY", "biller_category", 5),
        ("LOGIN", "success", "yes"),
        ("LOGIN", "success", 1),
        ("LOGIN", "device_id", 7),
        ("LOGIN", "customer.segment", "VIP"),
        ("LOGIN", "customer.segment", ["SALARIED"]),
        ("LOGIN", "customer.age_band", "25-30"),
        ("LOGIN", "customer.age_band", 1),
        ("LOGIN", "customer.account_age_days", "1460"),
        ("LOGIN", "customer.account_age_days", -1),
        ("LOGIN", "customer.account_age_days", True),
        ("SIM_SWAP", "customer", "not a block"),
        ("BENEFICIARY_ADD", "beneficiary.bank", 7),
        ("PASSWORD_RESET", "method", 7),
        ("MFS_CASHOUT", "agent_id", 7),
        ("REMITTANCE_IN", "source_country", 7),
        ("SALARY_CREDIT", "source", 7),
        ("DEVICE_CHANGE", "new_device_id", 7),
        ("ANALYST_VERDICT", "ref_seq", "1"),
        ("ANALYST_VERDICT", "ref_seq", 0),
        ("ANALYST_VERDICT", "verdict", "MAYBE"),
        ("RULES_UPDATE", "rules", "not a ruleset"),
    ],
)
def test_invalid_field_values(client, kind, path, bad_value):
    start_session(client)
    response = client.post("/decide", json=set_path(type_event(kind), path, bad_value))
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}
    assert sorted(_sessions["S-1"]["events"]) == [1]


@pytest.mark.parametrize("kind", MONEY_TYPES)
def test_unknown_account(client, kind):
    start_session(client)
    response = client.post("/decide", json=type_event(kind, account_id="A-999"))
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_ACCOUNT"}
    assert sorted(_sessions["S-1"]["events"]) == [1]


@pytest.mark.parametrize("payee", ["A-999", "X-771"])
def test_internal_counterparty_unknown_account(client, payee):
    start_session(client)
    body = type_event(
        "TRANSFER",
        rail="INTERNAL",
        counterparty=dict(COUNTERPARTY, account_id=payee),
    )
    response = client.post("/decide", json=body)
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_ACCOUNT"}

@pytest.mark.parametrize("kind", TYPE_VALUES)
def test_valid_event_gets_ack(client, kind):
    start_session(client)
    response = client.post("/decide", json=type_event(kind))
    assert response.status_code == 200, response.text
    body = response.json()
    if kind in MONEY_TYPES:
        assert body["decision"] in {"APPROVE", "DECLINE", "HOLD"}
        assert "balance_after" in body
    else:
        assert body == ACK
    assert sorted(_sessions["S-1"]["events"]) == [1, 2]