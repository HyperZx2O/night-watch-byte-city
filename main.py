import asyncio
import copy
import hashlib
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from rules import (
    CompileError,
    combine_matches,
    compile_ruleset,
    evaluate_compiled,
)

app = FastAPI()
logger = logging.getLogger(__name__)
decide_logger = logging.getLogger("decide")
decide_logger.setLevel(logging.INFO)
decide_logger.propagate = False
if not decide_logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    decide_logger.addHandler(_handler)


class DecideLogMiddleware:
    """One structured log line per /decide request (metadata only, no bodies)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("path") != "/decide":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        body = b""
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        replayed = False

        async def receive_replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = 500
        chunks: list[bytes] = []
        captured = 0

        async def send_wrapper(message):
            nonlocal status, captured
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                if captured < 65536:
                    chunks.append(chunk[: 65536 - captured])
                captured += len(chunk)
            await send(message)

        try:
            await self.app(scope, receive_replay, send_wrapper)
        finally:
            try:
                record: dict[str, Any] = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "method": scope.get("method"),
                    "path": "/decide",
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
                try:
                    parsed = json.loads(body or b"{}")
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    if isinstance(parsed.get("session_id"), str):
                        record["session_id"] = parsed["session_id"]
                    if isinstance(parsed.get("seq"), int) and not isinstance(
                        parsed.get("seq"), bool
                    ):
                        record["seq"] = parsed["seq"]
                    if isinstance(parsed.get("type"), str):
                        record["type"] = parsed["type"]
                try:
                    response = json.loads(b"".join(chunks) or b"{}")
                except Exception:
                    response = None
                if isinstance(response, dict):
                    if isinstance(response.get("decision"), str):
                        record["decision"] = response["decision"]
                    elif isinstance(response.get("error"), str):
                        record["error"] = response["error"]
                decide_logger.info(json.dumps(record))
            except Exception:
                pass


app.add_middleware(DecideLogMiddleware)

ACK: dict[str, Any] = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}

EVENT_TYPES = frozenset(
    {
        "ANALYST_VERDICT",
        "BENEFICIARY_ADD",
        "BILL_PAY",
        "CARD_TXN",
        "DEVICE_CHANGE",
        "LOGIN",
        "MFS_CASHOUT",
        "PASSWORD_RESET",
        "REMITTANCE_IN",
        "RULES_UPDATE",
        "SALARY_CREDIT",
        "SESSION_END",
        "SESSION_START",
        "SIM_SWAP",
        "TRANSFER",
    }
)
TYPE_FIELDS = {
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "CARD_TXN": (
        "customer",
        "account_id",
        "amount",
        "card_id",
        "merchant",
        "entry_mode",
    ),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "RULES_UPDATE": ("rules",),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "SIM_SWAP": ("customer",),
    "TRANSFER": (
        "customer",
        "account_id",
        "amount",
        "rail",
        "device_id",
        "geo",
        "counterparty",
    ),
}
TYPE_BLOCKS = {
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer",),
    "CARD_TXN": ("customer", "merchant"),
    "DEVICE_CHANGE": ("customer",),
    "LOGIN": ("customer",),
    "MFS_CASHOUT": ("customer",),
    "PASSWORD_RESET": ("customer",),
    "REMITTANCE_IN": ("customer",),
    "SALARY_CREDIT": ("customer",),
    "SIM_SWAP": ("customer",),
    "TRANSFER": ("customer", "counterparty"),
}
BLOCK_FIELDS = {
    "customer": (
        "id",
        "segment",
        "age_band",
        "account_age_days",
        "last_active_days",
        "avg_monthly_out",
        "home_geo",
    ),
    "counterparty": ("account_id", "bank", "name", "first_seen"),
    "beneficiary": ("account_id", "bank", "name"),
    "merchant": ("id", "category", "country"),
}
STRING_FIELDS = {
    "BILL_PAY": ("biller_category",),
    "CARD_TXN": ("card_id",),
    "DEVICE_CHANGE": ("old_device_id", "new_device_id"),
    "LOGIN": ("device_id", "geo"),
    "MFS_CASHOUT": ("agent_id", "geo"),
    "PASSWORD_RESET": ("device_id", "method"),
    "REMITTANCE_IN": ("source_country",),
    "SALARY_CREDIT": ("source",),
    "TRANSFER": ("device_id", "geo"),
}
SEGMENTS = frozenset(
    {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
)
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES
ENVELOPE_FIELDS = ("session_id", "seq", "type", "ts", "received_at")
CONFIG_FIELDS = (
    "night_start",
    "night_end",
    "hold_capacity_per_hour",
    "gap_timeout_ms",
    "accounts",
    "rules",
)
TS_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00")
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
TS_FORMAT = "%Y-%m-%dT%H:%M:%S+06:00"
DATE_FORMAT = "%Y-%m-%d"

MAX_GAP_MS = 5000
REQUEST_BUDGET_S = 6.5

_sessions: dict[str, dict[str, Any]] = {}


class TimedCondition(asyncio.Condition):
    """Condition.wait_for with a timeout (the timeout parameter was removed in Python 3.14)."""

    async def wait_for(self, predicate, timeout: float | None = None):
        if timeout is None:
            return await super().wait_for(predicate)
        try:
            async with asyncio.timeout(timeout):
                return await super().wait_for(predicate)
        except TimeoutError:
            return False


def error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def one_of(value: Any, choices: frozenset[str]) -> bool:
    return isinstance(value, str) and value in choices


def matches_date(value: Any, pattern: re.Pattern, fmt: str) -> bool:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        return False
    try:
        datetime.strptime(value, fmt)
    except ValueError:
        return False
    return True


def validate_envelope(body: dict[str, Any]) -> JSONResponse | None:
    for field in ENVELOPE_FIELDS:
        if body.get(field) is None:
            return error(400, "MISSING_FIELD")
    if not isinstance(body["session_id"], str) or not body["session_id"]:
        return error(400, "INVALID_FIELD")
    if not is_int(body["seq"]) or body["seq"] < 1:
        return error(400, "INVALID_FIELD")
    if not isinstance(body["type"], str):
        return error(400, "INVALID_FIELD")
    if not matches_date(body["ts"], TS_PATTERN, TS_FORMAT) or not matches_date(
        body["received_at"], TS_PATTERN, TS_FORMAT
    ):
        return error(400, "INVALID_FIELD")
    if body["type"] not in EVENT_TYPES:
        return error(400, "UNKNOWN_TYPE")
    return None


def validate_config(config: Any) -> JSONResponse | None:
    if not isinstance(config, dict):
        return error(400, "INVALID_FIELD")
    for field in CONFIG_FIELDS:
        if config.get(field) is None:
            return error(400, "MISSING_FIELD")
    if not matches_date(
        config["night_start"], TS_PATTERN, TS_FORMAT
    ) or not matches_date(config["night_end"], TS_PATTERN, TS_FORMAT):
        return error(400, "INVALID_FIELD")
    if not is_int(config["hold_capacity_per_hour"]) or not is_int(
        config["gap_timeout_ms"]
    ):
        return error(400, "INVALID_FIELD")
    if not isinstance(config["accounts"], list):
        return error(400, "INVALID_FIELD")
    for account in config["accounts"]:
        if not isinstance(account, dict):
            return error(400, "INVALID_FIELD")
        if any(
            account.get(field) is None
            for field in ("account_id", "customer_id", "balance")
        ):
            return error(400, "MISSING_FIELD")
        if (
            not isinstance(account["account_id"], str)
            or not isinstance(account["customer_id"], str)
            or not is_int(account["balance"])
        ):
            return error(400, "INVALID_FIELD")
    if not isinstance(config["rules"], dict):
        return error(400, "INVALID_FIELD")
    return None


def validate_block(name: str, block: Any) -> JSONResponse | None:
    if not isinstance(block, dict):
        return error(400, "INVALID_FIELD")
    for field in BLOCK_FIELDS[name]:
        if field not in block:
            return error(400, "MISSING_FIELD")
        if block[field] is None and not (
            name == "counterparty" and field == "first_seen"
        ):
            return error(400, "MISSING_FIELD")

    if name == "customer":
        if not isinstance(block["id"], str) or not isinstance(block["home_geo"], str):
            return error(400, "INVALID_FIELD")
        if not one_of(block["segment"], SEGMENTS) or not one_of(
            block["age_band"], AGE_BANDS
        ):
            return error(400, "INVALID_FIELD")
        for field in ("account_age_days", "last_active_days", "avg_monthly_out"):
            if not is_int(block[field]) or block[field] < 0:
                return error(400, "INVALID_FIELD")
    elif name == "counterparty":
        for field in ("account_id", "bank", "name"):
            if not isinstance(block[field], str):
                return error(400, "INVALID_FIELD")
        first_seen = block["first_seen"]
        if first_seen is not None and not matches_date(
            first_seen, DATE_PATTERN, DATE_FORMAT
        ):
            return error(400, "INVALID_FIELD")
    else:
        if any(not isinstance(block[field], str) for field in BLOCK_FIELDS[name]):
            return error(400, "INVALID_FIELD")
    return None


def validate_event_fields(body: dict[str, Any]) -> JSONResponse | None:
    kind = body["type"]
    for field in TYPE_FIELDS.get(kind, ()):
        if body.get(field) is None:
            return error(400, "MISSING_FIELD")
    for block in TYPE_BLOCKS.get(kind, ()):
        if problem := validate_block(block, body[block]):
            return problem

    if kind == "RULES_UPDATE" and not isinstance(body["rules"], dict):
        return error(400, "INVALID_FIELD")
    if kind == "ANALYST_VERDICT":
        if not is_int(body["ref_seq"]) or body["ref_seq"] < 1:
            return error(400, "INVALID_FIELD")
        if not one_of(body["verdict"], VERDICTS):
            return error(400, "INVALID_FIELD")
    if kind == "LOGIN" and not isinstance(body["success"], bool):
        return error(400, "INVALID_FIELD")
    if "amount" in TYPE_FIELDS.get(kind, ()):
        if not is_int(body["amount"]) or body["amount"] <= 0:
            return error(400, "INVALID_FIELD")
    if kind == "TRANSFER" and not one_of(body["rail"], RAILS):
        return error(400, "INVALID_FIELD")
    if kind == "CARD_TXN" and not one_of(body["entry_mode"], ENTRY_MODES):
        return error(400, "INVALID_FIELD")
    for field in STRING_FIELDS.get(kind, ()):
        if not isinstance(body[field], str):
            return error(400, "INVALID_FIELD")
    if (
        kind in ("TRANSFER", "MFS_CASHOUT")
        and "memo" in body
        and body["memo"] is not None
        and not isinstance(body["memo"], str)
    ):
        return error(400, "INVALID_FIELD")
    if kind in MONEY_TYPES and not isinstance(body["account_id"], str):
        return error(400, "INVALID_FIELD")
    return None


def validate_accounts(
    body: dict[str, Any], config: dict[str, Any]
) -> JSONResponse | None:
    known = {account["account_id"] for account in config["accounts"]}
    if body["type"] in MONEY_TYPES and body["account_id"] not in known:
        return error(400, "UNKNOWN_ACCOUNT")
    if (
        body["type"] == "TRANSFER"
        and body["rail"] == "INTERNAL"
        and body["counterparty"]["account_id"] not in known
    ):
        return error(400, "UNKNOWN_ACCOUNT")
    return None


def payload_hash(body: dict[str, Any]) -> str:
    payload = {key: value for key, value in body.items() if key != "received_at"}
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def new_session(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "config": config,
        "cond": TimedCondition(),
        "next_expected_seq": 1,
        "events": {},
        "buffer": {},
        "gap_seq": None,
        "gap_deadline": None,
        # Rule state (§9, §10.2 step 4)
        "history": [],
        "ruleset": None,
        "default": {"decision": "APPROVE", "reason": "NONE"},
        # Ledger state (§10.1–10.5)
        "balances": {a["account_id"]: a["balance"] for a in config["accounts"]},
        "reserved": {a["account_id"]: 0 for a in config["accounts"]},
        "frozen": set(),
        "fraud_payees": set(),
        "holds": {},
        "holds_per_hour": {},
    }


def evaluate_rules(session: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Single rule-engine entry point. Tests may replace it."""
    compiled = session["ruleset"]
    if not compiled:
        return combine_matches([], session["default"]) | {"facts": {}}
    return evaluate_compiled(
        compiled, session["default"], session["history"], body, session
    )


def available(session: dict[str, Any], account_id: str) -> int:
    return session["balances"][account_id] - session["reserved"][account_id]


def money_response(
    session: dict[str, Any], seq: int, body: dict[str, Any]
) -> dict[str, Any]:
    account_id = body["account_id"]
    amount = body["amount"]
    kind = body["type"]

    if kind in MONEY_IN_TYPES:
        session["balances"][account_id] += amount
        balance = available(session, account_id)
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance,
            "facts": {},
            "explanation": f"APPROVE: {amount} credited; available balance {balance}",
        }

    if account_id in session["frozen"]:
        balance = available(session, account_id)
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance,
            "facts": {},
            "explanation": f"DECLINE: account is frozen; available balance {balance}",
        }

    if available(session, account_id) < amount:
        balance = available(session, account_id)
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance,
            "facts": {},
            "explanation": (
                f"DECLINE: available balance {balance} is below amount {amount}"
            ),
        }

    verdict = evaluate_rules(session, body)
    decision = verdict["decision"]
    matched = list(verdict.get("matched_rules", []))
    reason_codes = list(verdict.get("reason_codes") or [verdict.get("reason", "NONE")])
    facts = verdict.get("facts", {}) or {}
    actions: list[dict[str, Any]] = []

    if decision == "HOLD":
        hour = body["ts"][:13]  # "YYYY-MM-DDTHH" on the Dhaka clock
        used = session["holds_per_hour"].get(hour, 0)
        if used >= session["config"]["hold_capacity_per_hour"]:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            session["holds_per_hour"][hour] = used + 1

    if decision == "DECLINE" and verdict["freeze"]:
        session["frozen"].add(account_id)
        actions = [{"type": "FREEZE", "account_id": account_id}]

    if decision == "APPROVE":
        session["balances"][account_id] -= amount
        if kind == "TRANSFER" and body["rail"] == "INTERNAL":
            payee = body["counterparty"]["account_id"]
            session["balances"][payee] += amount
    elif decision == "HOLD":
        session["reserved"][account_id] += amount
        session["holds"][seq] = {
            "account_id": account_id,
            "amount": amount,
            "status": "held",
            "type": kind,
            "rail": body.get("rail"),
            "counterparty": copy.deepcopy(body.get("counterparty")),
        }

    balance = available(session, account_id)
    head = f"{decision} by {matched[0] if matched else 'default'}"
    detail = f" ({', '.join(reason_codes)})"
    if facts:
        detail += "; facts: " + ", ".join(
            f"{name}={json.dumps(value, ensure_ascii=False)}"
            for name, value in facts.items()
        )
    explanation = head + detail + "."
    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance,
        "facts": facts,
        "explanation": explanation,
    }


def store_response(
    session: dict[str, Any], seq: int, digest: str, body: dict[str, Any]
) -> int:
    """The only place decisions are stored. Runs once per seq, in seq order."""
    status = 200
    kind = body["type"]
    if kind == "SESSION_START":
        ruleset_json = body["config"]["rules"]
        session["default"] = copy.deepcopy(ruleset_json["default"])
        try:
            compiled = compile_ruleset(ruleset_json)
        except CompileError:
            session["ruleset"] = None
            response = {"error": "COMPILATION_FAILED"}
            status = 422
        else:
            session["ruleset"] = compiled
            response = copy.deepcopy(ACK)
    elif kind == "RULES_UPDATE":
        ruleset_json = body["rules"]
        try:
            compiled = compile_ruleset(ruleset_json)
        except CompileError:
            response = {"error": "COMPILATION_FAILED"}
            status = 422
        else:
            session["ruleset"] = compiled
            session["default"] = copy.deepcopy(ruleset_json["default"])
            response = copy.deepcopy(ACK)
    elif kind == "ANALYST_VERDICT":
        ref_seq = body["ref_seq"]
        hold = session["holds"].get(ref_seq)
        if hold is not None and hold["status"] == "held":
            amount = hold["amount"]
            account = hold["account_id"]
            session["reserved"][account] -= amount
            if body["verdict"] == "FRAUD":
                hold["status"] = "released"
            else:
                session["balances"][account] -= amount
                hold["status"] = "captured"
                if hold.get("type") == "TRANSFER" and hold.get("rail") == "INTERNAL":
                    session["balances"][hold["counterparty"]["account_id"]] += amount
        if body["verdict"] == "FRAUD":
            transfer = next(
                (
                    item
                    for item in session["history"]
                    if item.get("seq") == ref_seq and item.get("type") == "TRANSFER"
                ),
                None,
            )
            if transfer is not None:
                session["fraud_payees"].add(transfer["counterparty"]["account_id"])
        response = copy.deepcopy(ACK)
    elif kind in MONEY_TYPES:
        response = money_response(session, seq, body)
    else:
        response = copy.deepcopy(ACK)

    session["events"][seq] = {
        "payload_hash": digest,
        "status": status,
        "response": response,
    }
    session["history"].append(copy.deepcopy(body))
    return status


def drain(session: dict[str, Any]) -> None:
    buffer = session["buffer"]
    nxt = session["next_expected_seq"]
    while nxt in buffer:
        item = buffer.pop(nxt)
        store_response(session, nxt, item["payload_hash"], item["body"])
        nxt += 1
    session["next_expected_seq"] = nxt


def advance(
    session: dict[str, Any], loop: asyncio.AbstractEventLoop, force: bool = False
) -> None:
    """The only function that changes ordering state. Call with the condition held."""
    drain(session)
    buffer = session["buffer"]
    if not buffer:
        session["gap_seq"] = None
        session["gap_deadline"] = None
        return

    nxt = session["next_expected_seq"]
    if session["gap_seq"] != nxt or session["gap_deadline"] is None:
        cap = min(session["config"]["gap_timeout_ms"], MAX_GAP_MS) / 1000
        session["gap_seq"] = nxt
        session["gap_deadline"] = loop.time() + cap

    if force and loop.time() >= session["gap_deadline"]:
        # The seq at next_expected never arrived in time: give it up and move to
        # the lowest buffered seq. A late copy of a given-up seq gets STALE_SEQ.
        session["next_expected_seq"] = min(buffer)
        session["gap_seq"] = None
        session["gap_deadline"] = None
        advance(session, loop)


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return error(400, "MALFORMED_JSON")
    if not isinstance(body, dict):
        return error(400, "MALFORMED_JSON")

    if problem := validate_envelope(body):
        return problem
    if body["type"] == "SESSION_START":
        if body.get("config") is None:
            return error(400, "MISSING_FIELD")
        if problem := validate_config(body["config"]):
            return problem
    if problem := validate_event_fields(body):
        return problem

    digest = payload_hash(body)
    loop = asyncio.get_running_loop()
    session = _sessions.get(body["session_id"])
    if session is None:
        if body["type"] != "SESSION_START":
            return error(400, "UNKNOWN_SESSION")
        session = new_session(body["config"])
        _sessions[body["session_id"]] = session

    cond: asyncio.Condition = session["cond"]
    seq = body["seq"]

    async with cond:
        if problem := validate_accounts(body, session["config"]):
            return problem

        events = session["events"]
        buffer = session["buffer"]

        if seq in events:
            if events[seq]["payload_hash"] != digest:
                return error(409, "PAYLOAD_MISMATCH")
            return JSONResponse(
                copy.deepcopy(events[seq]["response"]),
                status_code=events[seq]["status"],
            )

        if seq in buffer:
            if buffer[seq]["payload_hash"] != digest:
                return error(409, "PAYLOAD_MISMATCH")
        elif seq < session["next_expected_seq"]:
            return error(409, "STALE_SEQ")
        else:
            buffer[seq] = {"payload_hash": digest, "body": body}

        advance(session, loop)
        cond.notify_all()

        request_deadline = loop.time() + REQUEST_BUDGET_S
        while seq not in events:
            now = loop.time()
            if now >= request_deadline:
                break
            gap_deadline = session["gap_deadline"]
            limit = min(
                gap_deadline if gap_deadline is not None else now,
                request_deadline,
            )
            if now >= limit:
                advance(session, loop, force=True)
                cond.notify_all()
                continue
            await cond.wait_for(lambda: seq in events, timeout=limit - now)

        if seq in events:
            return JSONResponse(
                copy.deepcopy(events[seq]["response"]),
                status_code=events[seq]["status"],
            )

        logger.warning(
            "seq %s for session %s exceeded request budget",
            seq,
            body["session_id"],
        )
        return error(409, "STALE_SEQ")
