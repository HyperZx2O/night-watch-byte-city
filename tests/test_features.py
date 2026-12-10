from datetime import datetime, timedelta

from features import FEATURES

BASE = datetime.fromisoformat("2026-12-10T23:00:00+06:00")


def ts(minutes_before):
    return (BASE - timedelta(minutes=minutes_before)).isoformat()


def ev(seq, kind, minutes_before, **fields):
    body = {
        "seq": seq,
        "type": kind,
        "ts": ts(minutes_before),
        "received_at": ts(minutes_before),
    }
    body.update(fields)
    return body


def customer(identifier="C-1"):
    return {"id": identifier, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


SESSION = {}


def test_count_window_includes_boundary():
    history = [
        ev(1, "LOGIN", 45, customer=customer(), success=False),
        ev(2, "LOGIN", 46, customer=customer(), success=False),
        ev(3, "LOGIN", 10, customer=customer(), success=True),
    ]
    event = ev(4, "TRANSFER", 0, customer=customer(), account_id="A-1", amount=100)
    assert FEATURES["f.failed_logins_45m"](history, event, SESSION) == 1


def test_distinct_window_includes_boundary():
    history = [
        ev(1, "LOGIN", 60, customer=customer(), device_id="D-1"),
        ev(2, "LOGIN", 30, customer=customer(), device_id="D-2"),
        ev(3, "LOGIN", 61, customer=customer(), device_id="D-3"),
    ]
    event = ev(4, "LOGIN", 0, customer=customer(), device_id="D-4")
    assert FEATURES["f.devices_60m"](history, event, SESSION) == 2


def test_sum_window_includes_boundary():
    history = [
        ev(1, "TRANSFER", 30, account_id="A-1", amount=100),
        ev(2, "BILL_PAY", 10, account_id="A-1", amount=200),
        ev(3, "CARD_TXN", 31, account_id="A-1", amount=400),
    ]
    event = ev(4, "TRANSFER", 0, account_id="A-1", amount=50)
    assert FEATURES["f.out_sum_30m"](history, event, SESSION) == 300


def test_max_window_includes_boundary():
    history = [
        ev(1, "CARD_TXN", 30, card_id="CARD-1", amount=500),
        ev(2, "CARD_TXN", 10, card_id="CARD-1", amount=900),
        ev(3, "CARD_TXN", 31, card_id="CARD-1", amount=2000),
    ]
    event = ev(4, "CARD_TXN", 0, card_id="CARD-1", amount=100)
    assert FEATURES["f.card_max_30m"](history, event, SESSION) == 900


def test_minutes_since_uses_whole_minutes():
    history = [ev(1, "SIM_SWAP", 60, customer=customer())]
    event = ev(2, "TRANSFER", 0, customer=customer(), account_id="A-1", amount=100)
    assert FEATURES["f.mins_since_sim_swap"](history, event, SESSION) == 60
    assert FEATURES["f.mins_since_sim_swap"]([], event, SESSION) is None
