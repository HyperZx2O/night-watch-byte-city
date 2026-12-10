"""Hidden-night rule-engine edges via compile_ruleset / evaluate_compiled,
plus public-endpoint checks for RULES_UPDATE/SESSION_START failures (36-37).
"""

import copy

import pytest
from fastapi.testclient import TestClient

from features import FEATURES
from main import _sessions, app
from rules import combine_matches, compile_ruleset, evaluate_compiled
from conftest import (
    CUSTOMER,
    rules_payload as public_rules,
    start_session as start_public,
)

TS = "2026-12-10T22:30:00+06:00"
DEFAULT = {"decision": "APPROVE", "reason": "NONE"}


def ruleset(*rules):
    return {"version": "T", "default": DEFAULT, "rules": list(rules)}


def rule(rule_id, text, priority=10, enabled=True):
    return {
        "id": rule_id,
        "priority": priority,
        "enabled": enabled,
        "text": text,
    }


def event(**overrides):
    body = {
        "session_id": "S-1",
        "seq": 2,
        "type": "TRANSFER",
        "ts": TS,
        "received_at": TS,
        "customer": copy.deepcopy(CUSTOMER),
        "account_id": "A-113",
        "amount": 1000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": "2026-01-01",
        },
    }
    body.update(overrides)
    return body


def evaluate(compiled, current, history=None, session=None):
    return evaluate_compiled(compiled, DEFAULT, history or [], current, session or {})


def test_item21_single_leaf_rule_compiles_and_evaluates():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-1",
                "If the amount is at least 50000 Taka, decline it as "
                "mule activity, and keep checking the rest.",
            )
        )
    )
    assert compiled[0]["when"] == {
        "fact": "event.amount",
        "op": "gte",
        "value": 50000,
    }
    matched = evaluate(compiled, event(amount=60000))
    assert matched["decision"] == "DECLINE"
    assert matched["matched_rules"] == ["R-1"]
    unmatched = evaluate(compiled, event(amount=100))
    assert unmatched["decision"] == "APPROVE"
    assert unmatched["matched_rules"] == []


def test_item22_equal_priority_orders_by_id_codepoints():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-a",
                "If the amount is at least 100 Taka, hold it for the analysts "
                "as an account takeover, and keep checking the rest.",
                priority=10,
            ),
            rule(
                "R-B",
                "If the amount is at least 100 Taka, approve it with no fraud "
                "reason, and keep checking the rest.",
                priority=10,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["matched_rules"] == ["R-B", "R-a"]
    # Strictest win (HOLD > APPROVE); only the HOLD rule's reason is kept.
    assert result["decision"] == "HOLD"
    assert result["reason_codes"] == ["ACCOUNT_TAKEOVER"]


def test_strictest_wins_hold_then_decline_keeps_only_decline_reason():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-HOLD",
                "If the amount is at least 100 Taka, hold it for the analysts "
                "as an account takeover, and keep checking the rest.",
                priority=10,
            ),
            rule(
                "R-DECLINE",
                "If the amount is at least 100 Taka, decline it as mule "
                "activity, and keep checking the rest.",
                priority=20,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["matched_rules"] == ["R-HOLD", "R-DECLINE"]
    assert result["decision"] == "DECLINE"
    assert result["reason_codes"] == ["MULE_ACTIVITY"]
    assert result["freeze"] is False


def test_stop_rule_ends_evaluation_before_decline():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-HOLD-STOP",
                "If the amount is at least 100 Taka, hold it for the analysts "
                "as an account takeover, and don't check any further rules.",
                priority=10,
            ),
            rule(
                "R-DECLINE",
                "If the amount is at least 100 Taka, decline it as mule "
                "activity, and keep checking the rest.",
                priority=20,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["decision"] == "HOLD"
    assert result["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert result["matched_rules"] == ["R-HOLD-STOP"]
    assert result["freeze"] is False

    combined = combine_matches([compiled[0]], DEFAULT)
    assert combined["decision"] == "HOLD"
    assert combined["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert combined["freeze"] is False


def test_freeze_on_winning_decline_rule():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-HOLD",
                "If the amount is at least 100 Taka, hold it for the analysts "
                "as an account takeover, and keep checking the rest.",
                priority=10,
            ),
            rule(
                "R-DECLINE-FREEZE",
                "If the amount is at least 100 Taka, decline it as mule "
                "activity and freeze the account, and keep checking the rest.",
                priority=20,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["decision"] == "DECLINE"
    assert result["matched_rules"] == ["R-HOLD", "R-DECLINE-FREEZE"]
    assert result["reason_codes"] == ["MULE_ACTIVITY"]
    assert result["freeze"] is True

    combined = combine_matches(compiled, DEFAULT)
    assert combined["decision"] == "DECLINE"
    assert combined["reason_codes"] == ["MULE_ACTIVITY"]
    assert combined["freeze"] is True


def test_no_freeze_without_matched_decline_winner():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-HOLD",
                "If the amount is at least 100 Taka, hold it for the analysts "
                "as an account takeover, and keep checking the rest.",
                priority=10,
            ),
            rule(
                "R-DECLINE-FREEZE",
                "If the amount is at least 999999 Taka, decline it as mule "
                "activity and freeze the account, and keep checking the rest.",
                priority=20,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["decision"] == "HOLD"
    assert result["matched_rules"] == ["R-HOLD"]
    assert result["freeze"] is False
    assert result.get("actions", []) == []

    combined = combine_matches([compiled[0]], DEFAULT)
    assert combined["freeze"] is False


def test_none_dropped_when_other_reason_codes_present():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-NONE",
                "If the amount is at least 100 Taka, decline it with no fraud "
                "reason, and keep checking the rest.",
                priority=10,
            ),
            rule(
                "R-MULE",
                "If the amount is at least 100 Taka, decline it as mule "
                "activity, and keep checking the rest.",
                priority=20,
            ),
        )
    )
    result = evaluate(compiled, event(amount=500))
    assert result["decision"] == "DECLINE"
    assert result["matched_rules"] == ["R-NONE", "R-MULE"]
    assert result["reason_codes"] == ["MULE_ACTIVITY"]


def test_item23_disabled_rule_has_no_effect_on_decision_or_facts():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-OFF",
                "If the amount is at least 100 Taka, decline it as mule "
                "activity, and keep checking the rest.",
                enabled=False,
            )
        )
    )
    assert compiled == []
    result = evaluate(compiled, event(amount=500))
    assert result["decision"] == "APPROVE"
    assert result["matched_rules"] == []
    assert result["facts"] == {}


def test_item24_not_around_missing_fact_leaf_is_true():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-NOT",
                "If it is not the case that the memo contains any of these, "
                'ignoring case: "bonus", decline it as mule activity, '
                "and keep checking the rest.",
            )
        )
    )
    current = event()
    assert "memo" not in current
    result = evaluate(compiled, current)
    assert result["decision"] == "DECLINE"
    assert result["matched_rules"] == ["R-NOT"]


def test_item25_empty_in_is_false_and_empty_not_in_is_true():
    in_compiled = compile_ruleset(
        ruleset(
            rule(
                "R-IN",
                "If the rail is one of, decline it as mule activity, "
                "and keep checking the rest.",
            )
        )
    )
    assert in_compiled[0]["when"] == {"fact": "event.rail", "op": "in", "value": []}
    assert evaluate(in_compiled, event())["decision"] == "APPROVE"

    not_in_compiled = compile_ruleset(
        ruleset(
            rule(
                "R-NOTIN",
                "If the rail is none of, decline it as mule activity, "
                "and keep checking the rest.",
            )
        )
    )
    assert not_in_compiled[0]["when"] == {
        "fact": "event.rail",
        "op": "not_in",
        "value": [],
    }
    result = evaluate(not_in_compiled, event())
    assert result["decision"] == "DECLINE"
    assert result["matched_rules"] == ["R-NOTIN"]


def test_item26_contains_any_empty_string_matches_any_present_string():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-EMPTY",
                'If the memo contains any of these, ignoring case: "", '
                "decline it as mule activity, and keep checking the rest.",
            )
        )
    )
    assert compiled[0]["when"]["value"] == [""]
    result = evaluate(compiled, event(memo="anything at all"))
    assert result["matched_rules"] == ["R-EMPTY"]


def test_item27_contains_any_is_case_insensitive():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-CASE",
                'If the memo contains any of these, ignoring case: "BoNuS", '
                "decline it as mule activity, and keep checking the rest.",
            )
        )
    )
    result = evaluate(compiled, event(memo="invest bonus now"))
    assert result["matched_rules"] == ["R-CASE"]


def test_item28_gte_on_boolean_fact_is_false():
    compiled = compile_ruleset(
        ruleset(
            rule(
                "R-BOOL",
                "If the payee is new, decline it as mule activity, "
                "and keep checking the rest.",
            )
        )
    )
    compiled[0]["when"] = {
        "fact": "counterparty.is_new",
        "op": "gte",
        "value": 1,
    }
    current = event()
    current["counterparty"] = {
        "account_id": "X-771",
        "bank": "Eastern Bank",
        "name": "Rakib Traders",
        "first_seen": None,
    }
    result = evaluate(compiled, current)
    assert result["decision"] == "APPROVE"
    assert result["matched_rules"] == []


def test_item31_last_memo_missing_when_latest_transfer_has_no_memo():
    history = [
        {
            "seq": 1,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:31:00+06:00",
            "received_at": "2026-12-10T22:31:00+06:00",
            "account_id": "A-113",
            "amount": 100,
            "memo": "old memo",
        },
        {
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:32:00+06:00",
            "received_at": "2026-12-10T22:32:00+06:00",
            "account_id": "A-113",
            "amount": 100,
        },
    ]
    current = event(seq=3)
    assert FEATURES["f.last_memo"](history, current, {}) is None


def test_item32_amount_pct_with_zero_average_uses_divisor_one():
    current = event(amount=250)
    current["customer"] = dict(CUSTOMER, avg_monthly_out=0)
    assert FEATURES["txn.amount_pct_of_monthly_avg"]([], current, {}) == 25000


def test_item34_confirmed_fraud_stays_true_for_later_transfers_to_payee():
    session = {"fraud_payees": {"X-771"}}
    assert FEATURES["counterparty.confirmed_fraud"]([], event(), session) is True
    other = event()
    other["counterparty"] = dict(other["counterparty"], account_id="X-999")
    assert FEATURES["counterparty.confirmed_fraud"]([], other, session) is False


# --- public endpoint: Items 36-37 -------------------------------------------


def public_transfer(seq):
    return event(seq=seq)


def test_item36_failed_rules_update_keeps_previous_ruleset_and_duplicate_422(client):
    good = (
        "If the amount is at least 100 Taka, decline it as mule activity, "
        "and keep checking the rest."
    )
    bad = (
        "If the sky is blue, decline it as an account takeover, "
        "and keep checking the rest."
    )
    assert start_public(client, [good]).status_code == 200
    before = client.post("/decide", json=public_transfer(2)).json()
    assert before["decision"] == "DECLINE"
    assert before["reason_codes"] == ["MULE_ACTIVITY"]

    update_body = {
        "session_id": "S-1",
        "seq": 3,
        "type": "RULES_UPDATE",
        "ts": TS,
        "received_at": TS,
        "rules": public_rules(
            [bad], default={"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"}
        ),
    }
    failed = client.post("/decide", json=update_body)
    assert failed.status_code == 422
    assert failed.json() == {"error": "COMPILATION_FAILED"}

    duplicate = client.post("/decide", json=copy.deepcopy(update_body))
    assert duplicate.status_code == 422
    assert duplicate.json() == {"error": "COMPILATION_FAILED"}

    after = client.post("/decide", json=public_transfer(4)).json()
    assert after["decision"] == "DECLINE"
    assert after["reason_codes"] == ["MULE_ACTIVITY"]


def test_item37_failed_session_start_ruleset_money_events_get_default(client):
    bad = (
        "If the sky is blue, decline it as an account takeover, "
        "and keep checking the rest."
    )
    started = start_public(
        client,
        [bad],
        default={"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
    )
    assert started.status_code == 422
    assert started.json() == {"error": "COMPILATION_FAILED"}

    money = client.post("/decide", json=public_transfer(2))
    assert money.status_code == 200, money.text
    body = money.json()
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["MULE_ACTIVITY"]
    assert body["matched_rules"] == []
    assert body["balance_after"] == 80000
