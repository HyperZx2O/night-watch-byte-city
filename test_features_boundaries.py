from datetime import datetime, timedelta

from features import FEATURES

BASE = datetime.fromisoformat("2026-12-10T23:00:00+06:00")


def customer(identifier="C-1"):
    return {"id": identifier}


def ev(seq, kind, minutes_before=0, seconds_before=0, **fields):
    stamp = BASE - timedelta(minutes=minutes_before, seconds=seconds_before)
    body = {
        "seq": seq,
        "type": kind,
        "ts": stamp.isoformat(),
        "received_at": stamp.isoformat(),
    }
    body.update(fields)
    return body


def test_out_count_10m_boundary_includes_exactly_10_minutes():
    history = [
        ev(
            1,
            "TRANSFER",
            minutes_before=10,
            account_id="A-1",
            amount=100,
            customer=customer(),
        ),
        ev(
            2,
            "MFS_CASHOUT",
            minutes_before=10,
            seconds_before=1,
            account_id="A-1",
            amount=200,
            customer=customer(),
        ),
    ]
    event = ev(
        3,
        "TRANSFER",
        account_id="A-1",
        amount=999,
        customer=customer(),
    )
    assert FEATURES["f.out_count_10m"](history, event, {}) == 1


def test_failed_logins_20m_boundary_includes_exactly_20_minutes():
    history = [
        ev(
            1,
            "LOGIN",
            minutes_before=20,
            customer=customer(),
            device_id="D-1",
            geo="Dhaka",
            success=False,
        ),
        ev(
            2,
            "LOGIN",
            minutes_before=20,
            seconds_before=1,
            customer=customer("C-2"),
            device_id="D-1",
            geo="Dhaka",
            success=False,
        ),
        ev(
            3,
            "LOGIN",
            customer=customer(),
            device_id="D-1",
            geo="Dhaka",
            success=True,
        ),
    ]
    boundary_outside = ev(
        4,
        "LOGIN",
        minutes_before=20,
        seconds_before=1,
        customer=customer(),
        device_id="D-1",
        geo="Dhaka",
        success=False,
    )
    history.append(boundary_outside)
    event = ev(
        5,
        "TRANSFER",
        customer=customer(),
        account_id="A-1",
        amount=100,
    )
    assert FEATURES["f.failed_logins_20m"](history, event, {}) == 1


def test_card_30m_boundary_includes_exactly_30_minutes():
    history = [
        ev(1, "CARD_TXN", minutes_before=30, card_id="CARD-1", amount=100),
        ev(
            2,
            "CARD_TXN",
            minutes_before=30,
            seconds_before=1,
            card_id="CARD-1",
            amount=200,
        ),
        ev(3, "CARD_TXN", card_id="CARD-2", amount=999),
    ]
    event = ev(4, "CARD_TXN", card_id="CARD-1", amount=50)
    assert FEATURES["f.card_30m"](history, event, {}) == 1


def test_out_sum_30m_inc_includes_current_event():
    history = [
        ev(1, "TRANSFER", minutes_before=30, account_id="A-1", amount=100),
        ev(
            2,
            "BILL_PAY",
            minutes_before=30,
            seconds_before=1,
            account_id="A-1",
            amount=999,
        ),
    ]
    event = ev(3, "TRANSFER", account_id="A-1", amount=250)
    assert FEATURES["f.out_sum_30m_inc"](history, event, {}) == 350
    assert FEATURES["f.out_sum_30m_inc"]([], event, {}) == 250


def test_senders_15m_includes_current_event():
    history = [
        ev(
            1,
            "TRANSFER",
            minutes_before=15,
            account_id="A-2",
            amount=100,
            counterparty={"account_id": "X-1"},
        )
    ]
    event = ev(
        2,
        "TRANSFER",
        account_id="A-1",
        amount=100,
        counterparty={"account_id": "X-1"},
    )
    assert FEATURES["f.senders_15m"](history, event, {}) == 2
    assert FEATURES["f.senders_15m"]([], event, {}) == 1


def test_out_count_10m_excludes_current_event():
    history = [ev(1, "TRANSFER", minutes_before=5, account_id="A-1", amount=100)]
    event = ev(2, "TRANSFER", account_id="A-1", amount=250)
    assert FEATURES["f.out_count_10m"](history, event, {}) == 1
    assert FEATURES["f.out_count_10m"]([], event, {}) == 0


def test_customer_keyed_feature_is_null_without_customer_block():
    history = [
        ev(
            1,
            "LOGIN",
            minutes_before=10,
            customer=customer(),
            device_id="D-1",
            geo="Dhaka",
            success=False,
        )
    ]
    event = ev(2, "TRANSFER", account_id="A-1", amount=100)
    assert "customer" not in event
    assert FEATURES["f.failed_logins_20m"](history, event, {}) is None
