import json
from pathlib import Path

from fastapi.testclient import TestClient

from main import _sessions, app

NIGHT = json.loads(
    (Path(__file__).parent.parent / "doc" / "Night_Watch_Night_0.json").read_text()
)


def test_night0_deliveries():
    _sessions.clear()
    with TestClient(app) as client:
        for delivery in NIGHT["deliveries"]:
            response = client.post("/decide", json=delivery["event"])
            assert response.status_code == delivery["status"], response.text
            expected = delivery["body"]
            actual = response.json()
            for field in (
                "decision",
                "reason_codes",
                "matched_rules",
                "actions",
                "balance_after",
            ):
                if field in expected:
                    assert actual[field] == expected[field], (
                        delivery["event"]["seq"],
                        field,
                    )
            for name, value in expected.get("facts", {}).items():
                assert actual["facts"][name] == value, (delivery["event"]["seq"], name)
    _sessions.clear()
