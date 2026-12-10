"""Keyword-table features and built-in facts for the Night Watch rule engine."""

from datetime import date, datetime, timedelta
from typing import Any, Callable

Feature = Callable[[list[dict[str, Any]], dict[str, Any], dict[str, Any]], Any]

OUTGOING = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def field(event: dict[str, Any], path: str) -> Any:
    value: Any = event
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _candidates(
    history: list[dict[str, Any]],
    event: dict[str, Any],
    types: tuple[str, ...],
    key: str,
    window: int | None,
    include_current: bool,
    extra: Callable[[dict[str, Any]], bool] | None,
) -> list[dict[str, Any]] | None:
    current_key = field(event, key)
    if current_key is None:
        return None
    now = when(event["ts"])
    lower = now - timedelta(minutes=window) if window is not None else None
    pool = list(history) + ([event] if include_current else [])
    result: list[dict[str, Any]] = []
    for item in pool:
        if item.get("type") not in types:
            continue
        item_key = field(item, key)
        if (
            item_key is None
            or type(item_key) is not type(current_key)
            or item_key != current_key
        ):
            continue
        if window is not None:
            stamp = when(item["ts"])
            if stamp < lower or stamp > now:
                continue
        if extra is not None and not extra(item):
            continue
        result.append(item)
    return result


def count_feature(
    types: tuple[str, ...],
    key: str,
    window: int | None = None,
    include_current: bool = False,
    extra: Callable[[dict[str, Any]], bool] | None = None,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, window, include_current, extra)
        return None if items is None else len(items)

    return compute


def distinct_feature(
    types: tuple[str, ...],
    key: str,
    value_path: str,
    window: int | None = None,
    include_current: bool = False,
    extra: Callable[[dict[str, Any]], bool] | None = None,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, window, include_current, extra)
        if items is None:
            return None
        seen: list[tuple[str, Any]] = []
        for item in items:
            value = field(item, value_path)
            if value is None:
                continue
            marker = (type(value).__name__, value)
            if marker not in seen:
                seen.append(marker)
        return len(seen)

    return compute


def sum_feature(
    types: tuple[str, ...],
    key: str,
    window: int | None = None,
    include_current: bool = False,
    extra: Callable[[dict[str, Any]], bool] | None = None,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, window, include_current, extra)
        if items is None:
            return None
        return sum(
            value
            for item in items
            if (value := field(item, "amount")) is not None
            and not isinstance(value, bool)
            and isinstance(value, (int, float))
        )

    return compute


def max_feature(
    types: tuple[str, ...],
    key: str,
    window: int | None = None,
    include_current: bool = False,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, window, include_current, None)
        if not items:
            return None
        values = [field(item, "amount") for item in items]
        values = [
            value
            for value in values
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        ]
        return max(values) if values else None

    return compute


def latest_feature(
    types: tuple[str, ...],
    key: str,
    value_path: str,
    window: int | None = None,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, window, False, None)
        if not items:
            return None
        latest = max(items, key=lambda item: when(item["ts"]))
        return field(latest, value_path)

    return compute


def minutes_since_feature(
    types: tuple[str, ...],
    key: str,
    extra: Callable[[dict[str, Any]], bool] | None = None,
) -> Feature:
    def compute(history, event, session):
        items = _candidates(history, event, types, key, None, False, extra)
        if not items:
            return None
        latest = max(items, key=lambda item: when(item["ts"]))
        seconds = (when(event["ts"]) - when(latest["ts"])).total_seconds()
        return int(seconds // 60)

    return compute


FEATURES: dict[str, Feature] = {}


def add(name: str, function: Feature) -> None:
    FEATURES[name] = function


# --- features ----------------------------------------------------------------
add(
    "f.agents_90m",
    distinct_feature(("MFS_CASHOUT",), "account_id", "agent_id", 90, True),
)
add("f.bills_20m", count_feature(("BILL_PAY",), "account_id", 20))
add("f.card_30m", count_feature(("CARD_TXN",), "card_id", 30))
add("f.card_cnt_5m", count_feature(("CARD_TXN",), "card_id", 5))
add("f.card_count_10m", count_feature(("CARD_TXN",), "card_id", 10))
add("f.card_max_120m", max_feature(("CARD_TXN",), "card_id", 120, True))
add("f.card_max_30m", max_feature(("CARD_TXN",), "card_id", 30))
add("f.card_txn_15m", count_feature(("CARD_TXN",), "card_id", 15))
add("f.cash_count_60m", count_feature(("MFS_CASHOUT",), "customer.id", 60))
add("f.cash_max_45m", max_feature(("MFS_CASHOUT",), "account_id", 45))
add("f.cashouts_10m", count_feature(("MFS_CASHOUT",), "account_id", 10))
add(
    "f.cp_senders_30m",
    distinct_feature(("TRANSFER",), "counterparty.account_id", "account_id", 30, True),
)
add("f.cust_amt_60m", sum_feature(("TRANSFER", "LOGIN"), "customer.id", 60))
add(
    "f.dev_big_60m",
    count_feature(
        ("TRANSFER", "MFS_CASHOUT"),
        "device_id",
        60,
        False,
        lambda e: (field(e, "amount") or 0) >= 10000,
    ),
)
add(
    "f.dev_fail_30m",
    count_feature(
        ("LOGIN",), "device_id", 30, False, lambda e: field(e, "success") is False
    ),
)
add(
    "f.dev_people_60m",
    distinct_feature(("LOGIN", "TRANSFER"), "device_id", "customer.id", 60),
)
add("f.devices_60m", distinct_feature(("LOGIN",), "customer.id", "device_id", 60))
add(
    "f.failed_25m",
    count_feature(
        ("LOGIN",), "customer.id", 25, False, lambda e: field(e, "success") is False
    ),
)
for _window in (20, 30, 45, 60):
    add(
        f"f.failed_logins_{_window}m",
        count_feature(
            ("LOGIN",),
            "customer.id",
            _window,
            False,
            lambda e: field(e, "success") is False,
        ),
    )
add("f.last_memo", latest_feature(("TRANSFER",), "account_id", "memo"))
add(
    "f.last_out_memo", latest_feature(("TRANSFER", "MFS_CASHOUT"), "account_id", "memo")
)
add("f.last_reset_method", latest_feature(("PASSWORD_RESET",), "customer.id", "method"))
add(
    "f.mins_since_device_change",
    minutes_since_feature(("DEVICE_CHANGE",), "customer.id"),
)
add(
    "f.mins_since_fail",
    minutes_since_feature(
        ("LOGIN",), "customer.id", lambda e: field(e, "success") is False
    ),
)
add(
    "f.mins_since_login",
    minutes_since_feature(
        ("LOGIN",), "customer.id", lambda e: field(e, "success") is True
    ),
)
add("f.mins_since_out", minutes_since_feature(OUTGOING, "account_id"))
add("f.mins_since_reset", minutes_since_feature(("PASSWORD_RESET",), "customer.id"))
add("f.mins_since_sim_swap", minutes_since_feature(("SIM_SWAP",), "customer.id"))
add("f.new_device", latest_feature(("DEVICE_CHANGE",), "customer.id", "new_device_id"))
add("f.out_cnt_60m", count_feature(OUTGOING, "account_id", 60))
for _window in (10, 15, 20, 25, 30):
    add(f"f.out_count_{_window}m", count_feature(OUTGOING, "account_id", _window))
add(
    "f.out_new_sum_90m",
    sum_feature(
        ("TRANSFER",),
        "account_id",
        90,
        False,
        lambda e: field(e, "counterparty.first_seen") is None,
    ),
)
add("f.out_sum_30m_inc", sum_feature(OUTGOING, "account_id", 30, True))
for _window in (15, 30, 60, 90):
    add(f"f.out_sum_{_window}m", sum_feature(OUTGOING, "account_id", _window))
add(
    "f.payers_60m",
    distinct_feature(("TRANSFER",), "counterparty.account_id", "account_id", 60),
)
add(
    "f.senders_15m",
    distinct_feature(("TRANSFER",), "counterparty.account_id", "account_id", 15, True),
)
add(
    "f.senders_to_cp_60m",
    distinct_feature(("TRANSFER",), "counterparty.account_id", "account_id", 60, True),
)
add(
    "f.small_card_10m",
    count_feature(
        ("CARD_TXN",), "card_id", 10, False, lambda e: (field(e, "amount") or 0) <= 100
    ),
)
add("f.tr_max_60m", max_feature(("TRANSFER",), "account_id", 60))


# --- built-in facts ----------------------------------------------------------
def account_balance(history, event, session):
    account = field(event, "account_id")
    balances = session.get("balances", {})
    reserved = session.get("reserved", {})
    if account not in balances:
        return None
    return balances[account] - reserved.get(account, 0)


def txn_hour(history, event, session):
    return when(event["ts"]).hour


def txn_geo_is_home(history, event, session):
    geo = field(event, "geo")
    home = field(event, "customer.home_geo")
    return None if geo is None else geo == home


def txn_amount_pct(history, event, session):
    amount = field(event, "amount")
    avg = field(event, "customer.avg_monthly_out")
    if amount is None or avg is None:
        return None
    return (amount * 100) // max(1, avg)


def counterparty_is_new(history, event, session):
    if event.get("type") != "TRANSFER":
        return None
    return field(event, "counterparty.first_seen") is None


def first_seen_days(history, event, session):
    if event.get("type") != "TRANSFER":
        return None
    value = field(event, "counterparty.first_seen")
    if value is None:
        return None
    return (when(event["ts"]).date() - date.fromisoformat(value)).days


def confirmed_fraud(history, event, session):
    if event.get("type") != "TRANSFER":
        return None
    payee = field(event, "counterparty.account_id")
    return payee in session.get("fraud_payees", set())


def mins_since_beneficiary_add(history, event, session):
    if event.get("type") != "TRANSFER":
        return None
    payee = field(event, "counterparty.account_id")
    customer = field(event, "customer.id")
    earlier = [
        item
        for item in history
        if item.get("type") == "BENEFICIARY_ADD"
        and field(item, "beneficiary.account_id") == payee
        and field(item, "customer.id") == customer
    ]
    if not earlier:
        return None
    latest = max(earlier, key=lambda item: when(item["ts"]))
    return int((when(event["ts"]) - when(latest["ts"])).total_seconds() // 60)


add("account.balance", account_balance)
add("txn.hour", txn_hour)
add("txn.geo_is_home", txn_geo_is_home)
add("txn.amount_pct_of_monthly_avg", txn_amount_pct)
add("counterparty.is_new", counterparty_is_new)
add("counterparty.first_seen_days", first_seen_days)
add("counterparty.confirmed_fraud", confirmed_fraud)
add("counterparty.mins_since_beneficiary_add", mins_since_beneficiary_add)
