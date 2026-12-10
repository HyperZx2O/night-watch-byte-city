import copy
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from rules import compile_ruleset, evaluate_compiled
from conftest import CUSTOMER, rules_payload, start_session as start, transfer

TS = "2026-12-10T22:30:00+06:00"


def test_missing_memo_leaf_is_false_and_not_of_it_is_true():
    ruleset = rules_payload(
        [
            'If the memo contains any of these, ignoring case: "bonus", '
            "decline it as mule activity, and keep checking the rest."
        ]
    )
    compiled = compile_ruleset(ruleset)
    event = transfer(2)
    assert "memo" not in event

    base = evaluate_compiled(compiled, ruleset["default"], [], event, {})
    assert base["decision"] == "APPROVE"
    assert base["matched_rules"] == []

    wrapped = copy.deepcopy(compiled)
    wrapped[0]["when"] = {"not": wrapped[0]["when"]}
    negated = evaluate_compiled(wrapped, ruleset["default"], [], event, {})
    assert negated["decision"] == "DECLINE"
    assert negated["reason_codes"] == ["MULE_ACTIVITY"]
    assert negated["matched_rules"] == ["T-0"]


def test_rules_update_uses_new_ruleset_but_features_count_prior_history(client):
    start(client)
    first_body = transfer(2, ts="2026-12-10T23:10:00+06:00")
    first = client.post("/decide", json=first_body).json()
    assert first["decision"] == "APPROVE"
    assert first["balance_after"] == 79000

    update = {
        "session_id": "S-1",
        "seq": 3,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T23:11:00+06:00",
        "received_at": "2026-12-10T23:11:00+06:00",
        "rules": rules_payload(
            [
                "If the account has already sent 1 or more outgoing payments "
                "(transfers, MFS cash-outs, card payments or bill payments) in "
                "the 10 minutes before this one, decline it as mule activity, "
                "and keep checking the rest."
            ]
        ),
    }
    assert client.post("/decide", json=update).status_code == 200

    second = client.post(
        "/decide", json=transfer(4, ts="2026-12-10T23:15:00+06:00")
    ).json()
    assert second["decision"] == "DECLINE"
    assert second["reason_codes"] == ["MULE_ACTIVITY"]
    assert second["facts"]["f.out_count_10m"] == 1
    assert second["balance_after"] == 79000

    duplicate_first = client.post("/decide", json=first_body).json()
    assert duplicate_first == first


def test_concurrent_money_events_across_five_sessions(client):
    session_ids = [f"S-{index}" for index in range(5)]
    for session_id in session_ids:
        start(client, session_id=session_id)

    def money_event(session_id, seq):
        ts = f"2026-12-10T22:{30 + seq:02d}:00+06:00"
        return client.post(
            "/decide",
            json=transfer(seq, session_id=session_id, ts=ts, amount=100),
        )

    began = time.monotonic()
    with ThreadPoolExecutor(max_workers=30) as pool:
        futures = [
            pool.submit(money_event, session_id, seq)
            for session_id in session_ids
            for seq in range(2, 8)
        ]
        responses = [future.result(timeout=8) for future in futures]
    elapsed = time.monotonic() - began

    assert elapsed < 8
    assert len(responses) == 30
    assert all(response.status_code == 200 for response in responses)
    assert all("decision" in response.json() for response in responses)
    assert all(response.status_code != 500 for response in responses)


def test_defensive_transfer_with_null_memo_unicode_device_and_large_amount(client):
    start(client, balance=3_000_000_000)
    body = transfer(
        2,
        amount=2_147_483_648,
        device_id="ডিভাইস-🎛️-é",
        memo=None,
    )
    response = client.post("/decide", json=body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["decision"] == "APPROVE"
    assert isinstance(payload["balance_after"], int)
    assert payload["balance_after"] == 852_516_352
