import json
from pathlib import Path

from fastapi.testclient import TestClient

from main import _sessions, app

NIGHT = json.loads(
    (Path(__file__).parent.parent / "doc" / "Night_Watch_Night_0.json").read_text()
)


def test_night0_seq6_facts_contain_no_event_fields():
    _sessions.clear()
    with TestClient(app) as client:
        response = None
        for delivery in NIGHT["deliveries"]:
            response = client.post("/decide", json=delivery["event"])
            if delivery["event"]["seq"] == 6:
                break

    assert response is not None
    body = response.json()
    assert set(body["facts"]) == {
        "f.mins_since_sim_swap",
        "counterparty.is_new",
        "f.out_count_10m",
        "f.failed_logins_45m",
    }
    assert body["facts"] == {
        "f.mins_since_sim_swap": 15,
        "counterparty.is_new": True,
        "f.out_count_10m": 0,
        "f.failed_logins_45m": 2,
    }
    _sessions.clear()
