"""Corpus/hardening tests for the Night Watch rule compiler (rules.py).

Covers: canonical form, numeric comparisons (incl. the banned-word rule),
count features, enum eq/neq, membership, boolean facts, groups, negation,
outcome parsing, plus the Rule Language 1.7 R-2 reference rules, and a
whitelist assertion that every emitted fact exists in the keyword table.
"""

import json
from pathlib import Path

import pytest

from features import FEATURES
from rules import EVENT_FACTS, CompileError, compile_ruleset

NIGHT = json.loads(
    (Path(__file__).parent.parent / "doc" / "Night_Watch_Night_0.json").read_text()
)
R2 = NIGHT["deliveries"][4]["event"]["rules"]

LEAN = " decline it as mule activity, and keep checking the rest."


def ruleset(*texts):
    return {
        "version": "T",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": f"T-{i}", "priority": 10 + i, "enabled": True, "text": text}
            for i, text in enumerate(texts)
        ],
    }


def when(case):
    return compile_ruleset(ruleset(case))[0]["when"]


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


CORPUS = {
    # --- 2a: numeric comparisons -------------------------------------------
    "If the amount is 50000 Taka or more,": leaf("event.amount", "gte", 50000),
    "If amount is at least 50000 Taka,": leaf("event.amount", "gte", 50000),
    "If the amount is no less than 50000 Taka,": leaf("event.amount", "gte", 50000),
    "If the amount is 50000 or higher,": leaf("event.amount", "gte", 50000),
    "If the amount is 50000 Taka or less,": leaf("event.amount", "lte", 50000),
    "If the amount is no more than 50000 Taka,": leaf("event.amount", "lte", 50000),
    "If the amount is at most 50000 Taka,": leaf("event.amount", "lte", 50000),
    "If the amount is more than 50000 Taka,": leaf("event.amount", "gt", 50000),
    "If the amount is less than 50000 Taka,": leaf("event.amount", "lt", 50000),
    "If the customer's account age in days is at least 365 days,": leaf(
        "event.customer.account_age_days", "gte", 365
    ),
    "If the days since the customer's last activity is 90 or more,": leaf(
        "event.customer.last_active_days", "gte", 90
    ),
    "If the amount penalty percentage is more than 80,": leaf(
        "txn.amount_pct_of_monthly_avg", "gt", 80
    ),
    "If the Dhaka hour is less than 4,": leaf("txn.hour", "lt", 4),
    "If the available balance is 10000 Taka or more,": leaf(
        "account.balance", "gte", 10000
    ),
    "If the percentage of monthly average is at least 150,": leaf(
        "txn.amount_pct_of_monthly_avg", "gte", 150
    ),
    # --- 2b: counted events -------------------------------------------------
    "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one is at least 3,": leaf(
        "f.out_count_10m", "gte", 3
    ),
    "If there were 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one,": leaf(
        "f.out_count_10m", "gte", 1
    ),
    "If this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one,": leaf(
        "f.out_count_10m", "gte", 1
    ),
    "If the account has already sent 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 20 minutes before this event,": leaf(
        "f.out_count_20m", "gte", 2
    ),
    "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 25 minutes before this event is at least 4,": leaf(
        "f.out_count_25m", "gte", 4
    ),
    "If the customer has failed to log in 2 or more times in the 45 minutes before this event,": leaf(
        "f.failed_logins_45m", "gte", 2
    ),
    "If there were 3 or more failed logins by the customer in the 20 minutes before this event,": leaf(
        "f.failed_logins_20m", "gte", 3
    ),
    "If the number of failed logins in the 30 minutes before this event is at least 3,": leaf(
        "f.failed_logins_30m", "gte", 3
    ),
    "If the number of failed logins in the 60 minutes before this event is at least 5,": leaf(
        "f.failed_logins_60m", "gte", 5
    ),
    "If there were 2 or more card payments with the same card in the 30 minutes before this one,": leaf(
        "f.card_30m", "gte", 2
    ),
    "If the number of card payments with the same card in the 10 minutes before this one is at least 1,": leaf(
        "f.card_count_10m", "gte", 1
    ),
    "If there were 1 or more card payments in the 15 minutes before this event,": leaf(
        "f.card_txn_15m", "gte", 1
    ),
    "If there were 4 or more card payments in the 5 minutes before this event,": leaf(
        "f.card_cnt_5m", "gte", 4
    ),
    "If the number of transfers to this payee in the 15 minutes before this event is at least 2,": leaf(
        "f.senders_15m", "gte", 2
    ),
    "If the number of senders to this payee in the 60 minutes before this event is at least 1,": leaf(
        "f.payers_60m", "gte", 1
    ),
    "If the number of different senders to the payee in the 30 minutes before this event is 2 or more,": leaf(
        "f.cp_senders_30m", "gte", 2
    ),
    # --- 2c: enum equality --------------------------------------------------
    "If the rail is RTGS,": leaf("event.rail", "eq", "RTGS"),
    "If the transfer rail is not RTGS,": leaf("event.rail", "neq", "RTGS"),
    "If the customer is elderly,": leaf("event.customer.segment", "eq", "ELDERLY"),
    "If this transaction is for an elderly customer,": leaf(
        "event.customer.segment", "eq", "ELDERLY"
    ),
    "If the segment is not elderly,": leaf("event.customer.segment", "neq", "ELDERLY"),
    "If the customer is aged 60 or more,": leaf(
        "event.customer.age_band", "in", ["60+"]
    ),
    "If the customer is aged 18 to 25,": leaf("event.customer.age_band", "eq", "18-25"),
    "If the entry mode is online,": leaf("event.entry_mode", "eq", "ONLINE"),
    "If the verdict is fraud,": leaf("event.verdict", "eq", "FRAUD"),
    "If the transfer was sent by NPSB,": leaf("event.rail", "eq", "NPSB"),
    # --- 2d/2e: membership, missing, neq ------------------------------------
    'If the rail is one of "NPSB" and "RTGS",': leaf(
        "event.rail", "in", ["NPSB", "RTGS"]
    ),
    'If the rail is none of "NPSB", "RTGS",': leaf(
        "event.rail", "not_in", ["NPSB", "RTGS"]
    ),
    'If the transfer rail is none of these: "BEFTN",': leaf(
        "event.rail", "not_in", ["BEFTN"]
    ),
    'If the memo contains any of these, ignoring case: "Cash", "prize",': leaf(
        "event.memo", "contains_any", ["Cash", "prize"]
    ),
    "If the memo is missing or null,": leaf("event.memo", "is_missing", None),
    'If the memo is "student",': leaf("event.memo", "eq", "student"),
    'If the memo is "Student Fund",': leaf("event.memo", "eq", "Student Fund"),
    'If the rail is not equal to "INTERNAL",': leaf("event.rail", "neq", "INTERNAL"),
    'If the rail is something other than "INTERNAL",': leaf(
        "event.rail", "neq", "INTERNAL"
    ),
    # --- 2f: boolean facts ---------------------------------------------------
    "If the payee is new,": leaf("counterparty.is_new", "eq", True),
    "If it's a transfer to a payee they have never paid before,": leaf(
        "counterparty.is_new", "eq", True
    ),
    "If home geo is false,": leaf("txn.geo_is_home", "eq", False),
    "If the geo is home,": leaf("txn.geo_is_home", "eq", True),
    "If login succeeded is true,": leaf("event.success", "eq", True),
    "If the payee is a confirmed fraudster,": leaf(
        "counterparty.confirmed_fraud", "eq", True
    ),
    "If the counterparty is confirmed fraud,": leaf(
        "counterparty.confirmed_fraud", "eq", True
    ),
    "If confirmed fraud is false,": leaf("counterparty.confirmed_fraud", "eq", False),
    # --- 2g/2h: groups and negation ------------------------------------------
    "If both the amount is 50000 or more and the rail is RTGS,": {
        "all": [leaf("event.amount", "gte", 50000), leaf("event.rail", "eq", "RTGS")]
    },
    "If either the amount is 50000 or more or the rail is RTGS,": {
        "any": [leaf("event.amount", "gte", 50000), leaf("event.rail", "eq", "RTGS")]
    },
    "If all of these: the amount is 50000 or more, the rail is RTGS,": {
        "all": [leaf("event.amount", "gte", 50000), leaf("event.rail", "eq", "RTGS")]
    },
    "If any one of these: the amount is 50000 or more, the rail is RTGS,": {
        "any": [leaf("event.amount", "gte", 50000), leaf("event.rail", "eq", "RTGS")]
    },
    "If the amount is 50000 or more, the rail is RTGS and the payee is new,": {
        "all": [
            leaf("event.amount", "gte", 50000),
            leaf("event.rail", "eq", "RTGS"),
            leaf("counterparty.is_new", "eq", True),
        ]
    },
    "If it is not the case that the payee is new,": {
        "not": leaf("counterparty.is_new", "eq", True)
    },
    "If all of an empty list of conditions are met, which is always true,": {"all": []},
    "If any one of an empty list of conditions, which is never true,": {"any": []},
    # --- SIM recency and other numeric facts ---------------------------------
    "If the customer's SIM was swapped 60 minutes ago or less,": leaf(
        "f.mins_since_sim_swap", "lte", 60
    ),
    "If the SIM was swapped no more than 60 minutes ago,": leaf(
        "f.mins_since_sim_swap", "lte", 60
    ),
    "If it has been at least 90 days since the customer first paid this payee,": leaf(
        "counterparty.first_seen_days", "gte", 90
    ),
    "If the minutes since the beneficiary add is less than 30,": leaf(
        "counterparty.mins_since_beneficiary_add", "lt", 30
    ),
}


@pytest.mark.parametrize("case,expected", CORPUS.items(), ids=list(CORPUS))
def test_corpus_compiles_to_expected(case, expected):
    assert when(case + LEAN) == expected


def test_every_compiled_fact_exists_in_the_keyword_table():
    allowed = (
        set(FEATURES)
        | EVENT_FACTS
        | {
            "account.balance",
            "txn.hour",
            "txn.geo_is_home",
            "txn.amount_pct_of_monthly_avg",
            "counterparty.is_new",
            "counterparty.first_seen_days",
            "counterparty.confirmed_fraud",
            "counterparty.mins_since_beneficiary_add",
        }
    )

    def facts(node):
        if "fact" in node:
            yield node["fact"]
        for key in ("all", "any"):
            for child in node.get(key, []):
                yield from facts(child)
        if "not" in node:
            yield from facts(node["not"])

    for case in CORPUS:
        for name in facts(when(case + LEAN)):
            assert name in allowed, (name, case[:60])
    for rule in compile_ruleset(R2):
        for name in facts(rule["when"]):
            assert name in allowed, (name, rule["id"])


def test_memo_says_confirmed_fraud_never_maps_to_counterparty_fact():
    text = (
        "If the memo says confirmed fraud, decline it as account takeover, "
        "and keep checking the rest."
    )
    with pytest.raises(CompileError):
        compile_ruleset(ruleset(text))


MOVED_UNSEEN_CASES = [
    (
        "If at least 2 failed logins happened in the 45 minutes before this "
        "event, decline it as account takeover, and keep checking the rest.",
        {
            "id": "T-0",
            "when": leaf("f.failed_logins_45m", "gte", 2),
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
            "stop": False,
        },
    ),
    (
        "Keep checking the rest and decline it as mule activity if the "
        "customer segment is not equal to STUDENT.",
        {
            "id": "T-0",
            "when": leaf("event.customer.segment", "neq", "STUDENT"),
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY"},
            "stop": False,
        },
    ),
]


@pytest.mark.parametrize(
    "text,expected", MOVED_UNSEEN_CASES, ids=[case[0] for case in MOVED_UNSEEN_CASES]
)
def test_former_unseen_phrasings_compile_to_expected_trees(text, expected):
    assert compile_ruleset(ruleset(text))[0] == expected


@pytest.mark.parametrize("raw", ["student", "Student Fund", "StUdEnT"])
def test_memo_value_is_never_uppercased(raw):
    text = f'If the memo is "{raw}", decline it as mule activity, and keep checking the rest.'
    compiled = compile_ruleset(ruleset(text))
    assert compiled[0]["when"] == leaf("event.memo", "eq", raw)
    assert compiled[0]["when"]["value"] != raw.upper()


def test_r2_reference_rules_match_rule_language_1_7():
    expected = [
        {
            "id": "R-ATO-02",
            "when": {
                "all": [
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {
                        "any": [
                            {"fact": "event.amount", "op": "gte", "value": 50000},
                            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                        ]
                    },
                ]
            },
            "then": {
                "decision": "DECLINE",
                "reason": "ACCOUNT_TAKEOVER",
                "freeze": True,
            },
            "stop": True,
        },
        {
            "id": "R-ATO-03",
            "when": {
                "all": [
                    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                ]
            },
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
            "stop": False,
        },
    ]
    assert compile_ruleset(R2) == expected


# --- 4: outcome parsing ------------------------------------------------------

OUTCOME_CASES = [
    # decision word first, condition after "if"
    (
        "Approve it with no fraud reason if the amount is at least 100 Taka, "
        "and keep checking the rest.",
        {"decision": "APPROVE", "reason": "NONE"},
        False,
    ),
    # "hold it" + freeze absent
    (
        "Hold it for the analysts as card testing if the amount is at least 100 "
        "Taka, and don't check any further rules.",
        {"decision": "HOLD", "reason": "CARD_TESTING"},
        True,
    ),
    # freeze anywhere, stop phrase anywhere
    (
        "If the amount is at least 100 Taka, freeze the account and decline it "
        "as a dormant reactivation, and keep checking the rest.",
        {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": True},
        False,
    ),
    # bare verbs without "it"
    (
        "If the amount is at least 100 Taka, decline as an account takeover, "
        "and don't check any further rules.",
        {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER"},
        True,
    ),
    # reason with no fraud reason + freeze + stop true
    (
        "Approve it with no fraud reason and freeze the account if the amount "
        "is at least 100 Taka, and don't check any further rules.",
        {"decision": "APPROVE", "reason": "NONE", "freeze": True},
        True,
    ),
]


@pytest.mark.parametrize("text,expected_then,expected_stop", OUTCOME_CASES)
def test_outcome_parsing(text, expected_then, expected_stop):
    rule = compile_ruleset(ruleset(text))[0]
    assert rule["then"] == expected_then
    assert rule["stop"] is expected_stop
    assert rule["when"] == {"fact": "event.amount", "op": "gte", "value": 100}


# --- 6: negatives ------------------------------------------------------------

NEGATIVES = [
    # unknown phrase
    "If the device is haunted, decline it as mule activity, and keep checking the rest.",
    # fact outside the keyword table
    "If the risk score is above 80, decline it as mule activity, and keep checking the rest.",
    # no stop phrase
    "If the amount is at least 100 Taka, decline it as mule activity.",
    # two decisions
    (
        "If the amount is at least 100 Taka, approve it then decline it as mule "
        "activity, and keep checking the rest."
    ),
    # zero decisions
    "If the amount is at least 100 Taka, as mule activity, and keep checking the rest.",
    # banned vague boundary (Rule Language 1.7: "over" is not allowed)
    "If the amount is over 50000 Taka, decline it as mule activity, and keep checking the rest.",
]


@pytest.mark.parametrize("text", NEGATIVES)
def test_negative_texts_raise_compile_error(text):
    with pytest.raises(CompileError):
        compile_ruleset(ruleset(text))
