"""Offline latency benchmark: Night 0 replay + concurrent burst.

Run from the project root:  python scripts/benchmark.py
Uses only the stdlib plus the project dependencies (FastAPI TestClient).
"""

import copy
import json
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from main import _sessions, app

TS = "2026-12-10T22:30:00+06:00"
CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}


def percentile(values, pct):
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[index]


def report(label, samples_ms, total_s):
    print(
        f"{label}: n={len(samples_ms)} "
        f"median={statistics.median(samples_ms):.1f} ms "
        f"p95={percentile(samples_ms, 95):.1f} ms "
        f"total={total_s:.2f} s"
    )


def timed_post(client, body):
    began = time.perf_counter()
    client.post("/decide", json=body)
    return (time.perf_counter() - began) * 1000


def replay_night0(client):
    night = json.loads(
        (
            Path(__file__).resolve().parent.parent / "doc" / "Night_Watch_Night_0.json"
        ).read_text()
    )
    began = time.perf_counter()
    samples = [timed_post(client, d["event"]) for d in night["deliveries"]]
    report("Night 0 replay", samples, time.perf_counter() - began)


def start_body(session_id):
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": TS,
        "received_at": TS,
        "config": {
            "night_start": TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-113", "customer_id": "C-113", "balance": 80000}
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def transfer_body(session_id, seq):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": TS,
        "received_at": TS,
        "customer": copy.deepcopy(CUSTOMER),
        "account_id": "A-113",
        "amount": 100,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
    }


def concurrent_burst(client):
    session_ids = [f"B-{i}" for i in range(5)]
    for session_id in session_ids:
        client.post("/decide", json=start_body(session_id))
    began = time.perf_counter()
    with ThreadPoolExecutor(max_workers=30) as pool:
        futures = [
            pool.submit(timed_post, client, transfer_body(session_id, seq))
            for session_id in session_ids
            for seq in range(2, 8)
        ]
        samples = [future.result() for future in futures]
    report(
        "Concurrent burst (30 requests, 5 sessions)",
        samples,
        time.perf_counter() - began,
    )


def main():
    _sessions.clear()
    try:
        with TestClient(app) as client:
            replay_night0(client)
            _sessions.clear()
            concurrent_burst(client)
    finally:
        _sessions.clear()


if __name__ == "__main__":
    main()
