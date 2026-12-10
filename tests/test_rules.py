import json
from pathlib import Path

import pytest

from rules import CompileError, compile_ruleset

NIGHT = json.loads(
    (Path(__file__).parent.parent / "doc" / "Night_Watch_Night_0.json").read_text()
)
R2 = NIGHT["deliveries"][4]["event"]["rules"]

EXPECTED = [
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


def ruleset(*texts, priority=10):
    return {
        "version": "T",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": f"T-{index}",
                "priority": priority + index,
                "enabled": True,
                "text": text,
            }
            for index, text in enumerate(texts)
        ],
    }


def test_compiles_the_two_r2_rules():
    assert compile_ruleset(R2) == EXPECTED


def test_r1_wording_compiles_to_same_tree():
    rules = [R2["rules"][0]]
    rules[0] = dict(
        rules[0],
        text=NIGHT["deliveries"][0]["event"]["config"]["rules"]["rules"][0]["text"],
    )
    assert compile_ruleset(dict(R2, rules=rules))[0] == EXPECTED[0]


def test_paraphrases_of_ato02():
    text = (
        "Decline it as an account takeover and freeze the account if their SIM "
        "was swapped 60 minutes ago or less, it's a transfer to a payee they "
        "have never paid before, and either the amount is 50000 Taka or more or "
        "this account has already sent 1 or more outgoing payments (transfers, "
        "MFS cash-outs, card payments or bill payments) in the 10 minutes before "
        "this one. Don't check any further rules."
    )
    compiled = compile_ruleset(ruleset(text))
    assert compiled[0]["when"] == EXPECTED[0]["when"]
    assert compiled[0]["then"] == EXPECTED[0]["then"]
    assert compiled[0]["stop"] is True


def test_paraphrases_of_ato03():
    text = (
        "Hold it for the analysts as an account takeover if the customer has "
        "failed to log in at least 2 times in the 45 minutes before this event, "
        "and their SIM was swapped 60 minutes ago or less. Keep checking the rest."
    )
    compiled = compile_ruleset(ruleset(text))
    assert compiled[0]["when"] == EXPECTED[1]["when"]
    assert compiled[0]["then"] == EXPECTED[1]["then"]
    assert compiled[0]["stop"] is False


def test_unknown_phrase_raises_compile_error():
    text = (
        "If the sky is blue, decline it as an account takeover, "
        "and keep checking the rest."
    )
    with pytest.raises(CompileError):
        compile_ruleset(ruleset(text))


OUTCOME = " approve it with no fraud reason, and keep checking the rest."


def when(text):
    return compile_ruleset(ruleset(text + OUTCOME))[0]["when"]


@pytest.mark.parametrize(
    "text",
    [
        "If the amount is 50000 Taka or more,",
        "If the amount is at least 50000 Taka,",
        "If the amount of at least 50000 Taka,",
    ],
)
def test_gte_wording_family(text):
    assert when(text) == {"fact": "event.amount", "op": "gte", "value": 50000}


@pytest.mark.parametrize(
    "text",
    [
        "If the customer's SIM was swapped 60 minutes ago or less,",
        "If their SIM was swapped 60 minutes ago or less,",
        "If the SIM was swapped no more than 60 minutes ago,",
    ],
)
def test_lte_sim_wording_family(text):
    assert when(text) == {
        "fact": "f.mins_since_sim_swap",
        "op": "lte",
        "value": 60,
    }


@pytest.mark.parametrize(
    "text",
    [
        "If the amount is more than 50000 Taka,",
        "If amount is more than 50000 Taka,",
        "If the amount is more than 50000,",
    ],
)
def test_gt_wording_family(text):
    assert when(text) == {"fact": "event.amount", "op": "gt", "value": 50000}


@pytest.mark.parametrize(
    "text",
    [
        "If the amount is less than 50000 Taka,",
        "If amount is less than 50000 Taka,",
        "If the amount is less than 50000,",
    ],
)
def test_lt_wording_family(text):
    assert when(text) == {"fact": "event.amount", "op": "lt", "value": 50000}


@pytest.mark.parametrize(
    "text",
    [
        "If the account has already sent 1 or more outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one,",
        "If there were 1 or more outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one,",
        "If the number of outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one is at least 1,",
    ],
)
def test_out_count_wording_family(text):
    assert when(text) == {"fact": "f.out_count_10m", "op": "gte", "value": 1}


@pytest.mark.parametrize(
    "text",
    [
        "If the customer has failed to log in 2 or more times in the 45 minutes before this event,",
        "If the customer failed to log in at least 2 times in the 45 minutes before this event,",
        "If there were 2 or more failed logins by the customer in the 45 minutes before this event,",
    ],
)
def test_failed_logins_wording_family(text):
    assert when(text) == {"fact": "f.failed_logins_45m", "op": "gte", "value": 2}


@pytest.mark.parametrize(
    "text",
    [
        "If there were 1 or more card payments with the same card in the 10 minutes before this one,",
        "If the number of card payments with the same card in the 10 minutes before this one is at least 1,",
        "If there were at least 1 card payments with the same card in the 10 minutes before this one,",
    ],
)
def test_card_count_wording_family(text):
    assert when(text) == {"fact": "f.card_count_10m", "op": "gte", "value": 1}


@pytest.mark.parametrize(
    "text",
    [
        "If the number of senders to this payee in the 60 minutes before this event is at least 1,",
        "If the number of different senders to the payee in the 60 minutes before this event is 1 or more,",
        "If the number of senders to this payee in the 60 minutes before this event was at least 1,",
    ],
)
def test_transfer_senders_wording_family(text):
    assert when(text) == {"fact": "f.payers_60m", "op": "gte", "value": 1}


@pytest.mark.parametrize(
    "text",
    [
        'If the transfer rail is one of "NPSB" and "RTGS",',
        'If the rail is one of "NPSB", "RTGS",',
        'If the transfer rail is one of these: "NPSB" and "RTGS",',
    ],
)
def test_in_wording_family(text):
    assert when(text) == {
        "fact": "event.rail",
        "op": "in",
        "value": ["NPSB", "RTGS"],
    }


@pytest.mark.parametrize(
    "text",
    [
        'If the transfer rail is none of "NPSB" and "RTGS",',
        'If the rail is none of "NPSB", "RTGS",',
        'If the transfer rail is none of these: "NPSB" and "RTGS",',
    ],
)
def test_not_in_wording_family(text):
    assert when(text) == {
        "fact": "event.rail",
        "op": "not_in",
        "value": ["NPSB", "RTGS"],
    }


@pytest.mark.parametrize(
    "text",
    [
        'If the transfer rail is not equal to "INTERNAL",',
        'If the rail is something other than "INTERNAL",',
        'If the transfer rail is not equal to these: "INTERNAL",',
    ],
)
def test_neq_wording_family(text):
    assert when(text) == {
        "fact": "event.rail",
        "op": "neq",
        "value": "INTERNAL",
    }


@pytest.mark.parametrize(
    "text",
    [
        "If the memo is missing or null,",
        "If the memo is missing,",
        "If the memo is missing or null.",
    ],
)
def test_is_missing_wording_family(text):
    assert when(text) == {
        "fact": "event.memo",
        "op": "is_missing",
        "value": None,
    }


def test_disabled_rules_are_skipped_and_order_is_by_priority():
    texts = [
        "If the amount is at least 50000 Taka, hold it for the analysts as "
        "mule activity, and keep checking the rest.",
        "If the amount is at least 100 Taka, approve it with no fraud reason, "
        "and keep checking the rest.",
    ]
    ruleset_json = ruleset(*texts)
    ruleset_json["rules"][0]["priority"] = 20
    ruleset_json["rules"][1]["priority"] = 10
    ruleset_json["rules"][1]["enabled"] = False
    compiled = compile_ruleset(ruleset_json)
    assert [rule["then"]["decision"] for rule in compiled] == ["HOLD"]
