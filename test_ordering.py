import copy
import random
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from main import _sessions, app
from conftest import CUSTOMER, login, start_session as start

TS = "2026-12-10T22:30:00+06:00"
ACK = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}
CONFIG = {
    "night_start": TS,
    "night_end": "2026-12-11T04:00:00+06:00",
    "hold_capacity_per_hour": 5,
    "gap_timeout_ms": 1500,
    "accounts": [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
    "rules": {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [],
    },
}


def post(api, seq, **overrides):
    return api.post("/decide", json=login(seq, **overrides))


def test_in_order_delivery(api):
    start(api)
    for seq in (2, 3, 4):
        response = post(api, seq)
        assert response.status_code == 200, response.text
        assert response.json() == ACK

    session = _sessions["S-1"]
    assert session["next_expected_seq"] == 5
    assert session["buffer"] == {}
    assert sorted(session["events"]) == [1, 2, 3, 4]


def test_out_of_order_3_2_1(api):
    start(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_4 = pool.submit(post, api, 4)
        future_3 = pool.submit(post, api, 3)
        time.sleep(0.05)
        assert post(api, 2).json() == ACK
        assert future_4.result(timeout=5).json() == ACK
        assert future_3.result(timeout=5).json() == ACK

    session = _sessions["S-1"]
    assert session["next_expected_seq"] == 5
    assert session["buffer"] == {}
    assert sorted(session["events"]) == [1, 2, 3, 4]


def test_gap_timeout_then_late_copy_is_stale(api):
    start(api, gap_ms=100)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(post, api, 3)
        assert future.result(timeout=5).json() == ACK

    session = _sessions["S-1"]
    assert session["next_expected_seq"] == 4
    assert sorted(session["events"]) == [1, 3]

    response = post(api, 2)
    assert response.status_code == 409
    assert response.json() == {"error": "STALE_SEQ"}
    assert 2 not in session["events"]
    assert 2 not in session["buffer"]


def test_skipped_seq_never_gets_ack(api):
    start(api, gap_ms=100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_3 = pool.submit(post, api, 3)
        future_5 = pool.submit(post, api, 5)
        assert future_3.result(timeout=5).json() == ACK
        assert future_5.result(timeout=5).json() == ACK

    session = _sessions["S-1"]
    assert sorted(session["events"]) == [1, 3, 5]
    late = post(api, 2)
    assert late.status_code == 409
    assert late.json() == {"error": "STALE_SEQ"}
    assert 2 not in session["events"]
    assert 2 not in session["buffer"]


def test_buffered_duplicate_returns_same_ack_after_gap_fills(api):
    start(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        original = pool.submit(post, api, 3)
        time.sleep(0.05)
        duplicate = pool.submit(post, api, 3, received_at="2027-01-01T00:00:00+06:00")
        time.sleep(0.05)
        assert post(api, 2).json() == ACK
        assert original.result(timeout=5).json() == ACK
        assert duplicate.result(timeout=5).json() == ACK

    session = _sessions["S-1"]
    assert session["buffer"] == {}
    assert sorted(session["events"]) == [1, 2, 3]
    assert session["events"][3]["response"] == ACK


def test_buffered_duplicate_with_different_payload(api):
    start(api)
    with ThreadPoolExecutor(max_workers=1) as pool:
        original = pool.submit(post, api, 3)
        time.sleep(0.05)
        response = post(api, 3, success=False)
        assert response.status_code == 409
        assert response.json() == {"error": "PAYLOAD_MISMATCH"}
        assert original.result(timeout=5).json() == ACK


def test_two_waiters_on_same_gap_both_finish(api):
    start(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_3 = pool.submit(post, api, 3)
        future_4 = pool.submit(post, api, 4)
        time.sleep(0.05)
        assert post(api, 2).json() == ACK
        assert future_3.result(timeout=5).json() == ACK
        assert future_4.result(timeout=5).json() == ACK

    session = _sessions["S-1"]
    assert session["next_expected_seq"] == 5
    assert session["buffer"] == {}
    assert sorted(session["events"]) == [1, 2, 3, 4]


def test_single_request_1500ms_returns_under_2s(api):
    start(api, gap_ms=1500)
    began = time.monotonic()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(post, api, 3)
        assert future.result(timeout=5).json() == ACK
    elapsed = time.monotonic() - began

    assert 1.3 <= elapsed < 2.0
    assert _sessions["S-1"]["next_expected_seq"] == 4


def test_gap_expiry_with_no_other_buffered_seq_is_fast(api):
    start(api, gap_ms=20)
    began = time.monotonic()
    response = post(api, 3)
    elapsed = time.monotonic() - began

    assert response.json() == ACK
    assert elapsed < 0.5
    assert _sessions["S-1"]["next_expected_seq"] == 4


def test_fifty_concurrent_out_of_order_requests(api):
    start(api)
    seqs = random.Random(42).sample(range(2, 52), 50)
    began = time.monotonic()
    with ThreadPoolExecutor(max_workers=50) as pool:
        futures = [pool.submit(post, api, seq) for seq in seqs]
        responses = [future.result(timeout=8) for future in futures]
    elapsed = time.monotonic() - began

    assert elapsed < 8.0
    assert all(response.status_code != 500 for response in responses)
    assert all("error" not in response.json() for response in responses)


def test_gap2_waits_on_its_own_deadline(api):
    # Seq 2 never arrives, so seq 3 waits on gap 1 and times out at ~0.8 s.
    # Seq 5 is buffered behind seq 4, which never arrives either: its own gap
    # opens only after seq 3 is skipped, and it times out ~0.8 s later.
    start(api, gap_ms=800)
    with ThreadPoolExecutor(max_workers=2) as pool:
        began = time.monotonic()
        future_3 = pool.submit(post, api, 3)
        future_5 = pool.submit(post, api, 5)
        assert future_3.result(timeout=5).json() == ACK
        first_done = time.monotonic() - began
        assert future_5.result(timeout=5).json() == ACK
        total = time.monotonic() - began

    assert 0.6 <= first_done < 1.4
    assert 1.4 <= total < 2.6
    session = _sessions["S-1"]
    assert sorted(session["events"]) == [1, 3, 5]
    assert session["buffer"] == {}