"""Unseen rule wordings, asserted only to compile. Passing as of the
compiler fix for the two former failures (now also in test_rules_corpus.py
with expected trees).

Each parametrized id is the full sentence, so failures name the sentence.
"""

import pytest

from rules import compile_ruleset

SENTENCES = [
    # at least N (count stated before the kind)
    "If at least 2 failed logins happened in the 45 minutes before this event, decline it as account takeover, and keep checking the rest.",
    # N or more
    "If the first seen days is 200 or more, hold it for the analysts as dormant reactivation, and do not check any further rules.",
    # no more than N
    "Approve it with no fraud reason if the percentage of monthly average is no more than 25, and keep checking the rest.",
    # N or less
    "If the minutes since the beneficiary add is 15 or less, decline it as mule activity, and keep checking the rest.",
    # is one of with quoted values
    'If the merchant category is one of "GROCERY", "CAFE" or "PHARMACY", hold it for the analysts as card testing, and do not check any further rules.',
    # is none of, freeze + reason before the condition
    'Freeze the account and decline it as a social engineering scam if the biller category is none of "ELECTRICITY" and "WATER", and keep checking the rest.',
    # is missing or null
    "If the device id is missing or null, approve it with no fraud reason, and do not check any further rules.",
    # both ... and ... (three conjuncts)
    "If both the amount is 91000 Taka or more and the rail is RTGS and the payee is new, decline it as mule activity, and keep checking the rest.",
    # either ... or ...
    "If either the Dhaka hour is less than 4 or the amount is 66000 Taka or more, hold it for the analysts as an account takeover, and do not check any further rules.",
    # is not equal to, with the stop phrase first and outcome before the condition
    "Keep checking the rest and decline it as mule activity if the customer segment is not equal to STUDENT.",
]


def ruleset(text):
    return {
        "version": "U",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "U-0", "priority": 10, "enabled": True, "text": text}],
    }


@pytest.mark.parametrize("sentence", SENTENCES, ids=SENTENCES)
def test_unseen_phrasing_compiles(sentence):
    compiled = compile_ruleset(ruleset(sentence))
    assert isinstance(compiled, list)
    assert len(compiled) == 1
    assert "when" in compiled[0]
