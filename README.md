# Night Watch: Byte City Fraud Decision Service

Team Dillydalliers. Submission for the Byte City AI Hackathon, RUET CSE Fest.

Night Watch is a FastAPI service that protects a simulated bank during overnight
"micro-nights". For every event it receives on `POST /decide`, the service
validates the request, restores the event's place in the night, applies the
bank ledger, compiles the night's English fraud rules, evaluates them against
computed facts, and returns a single decision response.

The service implements the Night Watch Problem Statement (sections 5 to 10) and the
companion Rule Language (sections 1 and 2), including the Night 0 (`P-03`) replay scenario
shipped in `doc/`.

## Quick start

### Requirements

- Python 3.14
- Dependencies in `requirements.txt` (FastAPI, Uvicorn, pytest)

```bash
pip install -r requirements.txt
```

### Run

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

Run one worker. Session, ordering, ledger, and rule state are held
in memory per process and guarded by a per-session `asyncio.Condition`. State
resets on restart. In production, expose the service at a public HTTPS base URL
(the grader calls only `/health` and `/decide`).

### Test

```bash
pytest -q
```

The suite collects 576 tests (575 passed, 1 skipped at the last full run) and
covers validation, ordering, the ledger, hold capacity, verdict flows, rule
compilation/paraphrases, feature boundaries, 422 handling, and the full
Night 0 replay.

Latency, measured offline with the benchmark script (TestClient, no network):
Night 0 replay median 1.1 ms, p95 36.9 ms; 30-request concurrent burst across
5 sessions median 35.5 ms, p95 44.8 ms. Run it with
`python scripts/benchmark.py`.

## API

| Method | Path      | Purpose                                                                 |
| ------ | --------- | ----------------------------------------------------------------------- |
| `GET`  | `/health` | Returns `200 {"status":"ok"}`.                                          |
| `POST` | `/decide` | Receives one event as JSON and returns the decision response as JSON.   |

Every event type uses `POST /decide`; the `type` field selects the handler.
Accepted non-money events return ACK:

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

Money events return `APPROVE`, `HOLD`, or `DECLINE` with `reason_codes`,
`matched_rules`, `actions`, `balance_after`, `facts`, and `explanation`.
Events that reached the rule engine carry the facts read by enabled rules of
the live ruleset (`event.*` fields drive conditions but are not echoed in
`facts`); other responses carry `facts: {}`.

Error responses are `{"error":"<CODE>"}` with both status and code graded:

| Status | Code                | Meaning                                             |
| ------ | ------------------- | --------------------------------------------------- |
| 400    | `MALFORMED_JSON`    | Body is not valid JSON or not a JSON object.        |
| 400    | `MISSING_FIELD`     | Required field absent or null.                      |
| 400    | `INVALID_FIELD`     | Wrong type or impossible value.                     |
| 400    | `UNKNOWN_TYPE`      | `type` is not a known event type.                   |
| 400    | `UNKNOWN_SESSION`   | No `SESSION_START` for this `session_id`.           |
| 400    | `UNKNOWN_ACCOUNT`   | `account_id` (or INTERNAL payee) not in config.     |
| 409    | `PAYLOAD_MISMATCH`  | Same `seq`, different payload.                      |
| 409    | `STALE_SEQ`         | Event arrived after its `seq` was given up.         |
| 422    | `COMPILATION_FAILED`| A valid ruleset could not be compiled.              |

## How it works

1. Validation. The service checks the envelope (`session_id`, `seq`, `type`, `ts`,
   `received_at`), per-type required fields, nested blocks
   (customer / counterparty / beneficiary / merchant), enums, timestamps,
   amounts, and account membership before it changes any state.
   Invalid (4xx) events store nothing and do not take their `seq`.
2. Ordering and idempotency. Per session, the service processes events strictly in
   `seq` order (`next_expected_seq`, buffered out-of-order events, gap timeout
   capped at 5 s, 6.5 s request budget). Payload hashes exclude `received_at`,
   so duplicates return the stored response and status; a different payload
   for the same `seq` is `409 PAYLOAD_MISMATCH`, and a late copy of a skipped
   `seq` is `409 STALE_SEQ`.
3. Money ledger. Opening balances come from `config.accounts`. The ledger always credits money-in, declines money-out from frozen accounts, declines when the available balance is insufficient, and applies approved debits (INTERNAL transfers credit the
   payee immediately). HOLD reserves funds against hourly analyst capacity,
   and a freezing DECLINE freezes the account for the rest of the night.
   `ANALYST_VERDICT` releases or captures held reservations (crediting an
   INTERNAL payee on LEGIT) and records FRAUD payees for
   `counterparty.confirmed_fraud`.
4. Rule engine. Rulesets arrive as JSON metadata plus one English `text`
   per rule. `rules.py` canonicalizes the text and compiles it with shape
   parsers (comparisons, counted windows, enums, membership, missing/neq,
   booleans, `all`/`any`/`not` groups) into condition trees that use only
   keyword-table facts. Evaluation walks enabled rules by priority (ties by
   id), honors `stop`, and combines matches per the spec decisions below.
   Uncompilable text raises `CompileError` -> `422 COMPILATION_FAILED`: a
   failed `SESSION_START` keeps its config/default with no rules, and a failed
   `RULES_UPDATE` keeps the previous ruleset and default.
5. Facts and features. `features.py` implements every keyword-table feature
   and built-in fact from session history (counts, distinct counts, sums,
   maxima, latest values, minutes-since), with inclusive window boundaries
   `[t-W, t]`, missing keys becoming `null`, and strict leaf typing (§1.4).

## Project structure

```
.
├── main.py            # FastAPI app: validation, ordering, ledger, /decide pipeline
├── rules.py           # Rule compiler (canonicalize → shapes → trees) and evaluator
├── features.py        # Keyword-table features and built-in facts
├── requirements.txt   # Python 3.14 dependencies
├── scripts/benchmark.py  # Offline latency benchmark (median/p95)
├── README.md
├── doc/               # Problem statement, rule language, Night 0 scenario
└── tests/             # Validation, ordering, ledger, verdicts, compiler, features, Night 0
```

## Spec decisions

a. Multiple matched rules. When several rules match, the winning decision
   is the strictest (`DECLINE > HOLD > APPROVE`); a matched rule with
   `stop: true` ends evaluation. `reason_codes` contains only the reasons of
   matched rules whose decision equals the winning decision, in evaluation
   order, and `freeze` is true only if a winning DECLINE rule freezes the
   account. (Problem Statement §8.2 and §9; organizer clarification.)

b. DECLINE `balance_after`. For `DECLINE`, `balance_after` is the available
   balance after the event. (Problem Statement §8.2.)

## Limitations

- State is in-memory per process and resets on restart; the service must run with one worker.
- The rule compiler covers the Rule Language §1.7 conventions and the paraphrases in the test corpus. Unseen wording outside those shapes returns `422 COMPILATION_FAILED` instead of guessing.
- Only the Night 0 replay is verified end-to-end against grader expected bodies; no live grader nights have been run.
- Latency numbers above were measured offline via TestClient, not on production hosting or a live network.
- Requires Python 3.14.

## AI tools used

- Claude guided the entire project.
- OpenCode (models HY4 and Muse Ember 1.1) was used to build the project.
