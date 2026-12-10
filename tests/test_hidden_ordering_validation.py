"""Hidden-night style checks: ordering, deduplication, and validation edges.

Each test asserts the Problem Statement answer (§6, §8.4, §7).
"""

import copy
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER, login, start_session as start, transfer

TS = "2026-12-10T22:30:00+06:00"
NIGHT_END = "2026-12-11T04:00:00+06:00"
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def test_item1_duplicate_of_buffered_seq_returns_same_final_response(client):
    start(client)
    original_body = login(3)
    with ThreadPoolExecutor(max_workers=2) as pool:
        original = pool.submit(lambda: client.post("/decide", json=original_body))
        time.sleep(0.05)
        duplicate = pool.submit(
            lambda: client.post("/decide", json=copy.deepcopy(original_body))
        )
        time.sleep(0.05)
        filled = client.post("/decide", json=login(2))
        original_response = original.result(timeout=5)
        duplicate_response = duplicate.result(timeout=5)

    assert filled.json() == ACK
    assert original_response.status_code == 200
    assert duplicate_response.status_code == 200
    assert duplicate_response.json() == original_response.json() == ACK


def test_item2_late_seq_after_gap_timeout_is_stale(client):
    start(client, gap_ms=200)
    waited = client.post("/decide", json=login(3))
    assert waited.status_code == 200, waited.text
    assert waited.json() == ACK

    late = client.post("/decide", json=login(2))
    assert late.status_code == 409
    assert late.json() == {"error": "STALE_SEQ"}


def test_item3_far_future_seq_still_times_out_on_gap(client):
    gap_ms = 400
    start(client, gap_ms=gap_ms)
    began = time.monotonic()
    response = client.post("/decide", json=login(500))
    elapsed = time.monotonic() - began

    assert response.status_code == 200, response.text
    assert response.json() == ACK
    assert elapsed < (gap_ms + 500) / 1000


def test_item4_given_up_seq_with_different_payload_is_stale_not_mismatch(client):
    start(client, gap_ms=200)
    assert client.post("/decide", json=login(3)).json() == ACK

    late_different = client.post("/decide", json=login(2, success=False, geo="Sylhet"))
    assert late_different.status_code == 409
    assert late_different.json() == {"error": "STALE_SEQ"}


def test_item5_sessions_with_same_seqs_do_not_share_responses(client):
    start(client, session_id="S-A", balance=80000)
    start(client, session_id="S-B", balance=50000)

    a2 = client.post("/decide", json=transfer(2, session_id="S-A", amount=1000)).json()
    b2 = client.post("/decide", json=transfer(2, session_id="S-B", amount=5000)).json()
    assert a2["balance_after"] == 79000
    assert b2["balance_after"] == 45000
    assert a2 != b2

    a3 = client.post("/decide", json=transfer(3, session_id="S-A", amount=1000)).json()
    b3 = client.post("/decide", json=transfer(3, session_id="S-B", amount=5000)).json()
    assert a3["balance_after"] == 78000
    assert b3["balance_after"] == 40000

    a2_again = client.post(
        "/decide", json=transfer(2, session_id="S-A", amount=1000)
    ).json()
    assert a2_again == a2


def test_items6_boundary_timestamps_accepted(client):
    start(client)
    at_start = client.post("/decide", json=login(2, ts=TS))
    at_end = client.post("/decide", json=login(3, ts=NIGHT_END))
    assert at_start.status_code == 200, at_start.text
    assert at_end.status_code == 200, at_end.text
    assert at_start.json() == ACK
    assert at_end.json() == ACK


def test_item7_amount_2_to_the_53_accepted(client):
    start(client, balance=2**54)
    response = client.post("/decide", json=transfer(2, amount=2**53))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert isinstance(body["balance_after"], int)
    assert body["balance_after"] == 2**53


def test_item8_memo_null_and_memo_absent_both_accepted_on_transfer(client):
    start(client)
    null_memo = client.post("/decide", json=transfer(2, memo=None))
    absent_memo = client.post("/decide", json=transfer(3))
    assert null_memo.status_code == 200, null_memo.text
    assert absent_memo.status_code == 200, absent_memo.text
    assert null_memo.json()["decision"] == "APPROVE"
    assert absent_memo.json()["decision"] == "APPROVE"


def test_memo_wrong_type_is_invalid_and_does_not_take_seq(client):
    start(client)
    bad = client.post("/decide", json=transfer(2, memo=123))
    assert bad.status_code == 400
    assert bad.json() == {"error": "INVALID_FIELD"}

    good = client.post("/decide", json=transfer(2, memo="ok"))
    assert good.status_code == 200, good.text
    assert good.json()["decision"] == "APPROVE"


def test_item10_future_first_seen_accepted(client):
    start(client)
    response = client.post("/decide", json=transfer(2, first_seen="2099-01-01"))
    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "APPROVE"
