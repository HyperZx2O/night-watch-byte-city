"""Compiler and evaluator for the Night Watch rule language.

The compiler canonicalizes text, then applies shape parsers (one per wording
family) plus a small all/any/not grammar. It never invents a keyword.
"""

import re
import unicodedata
from typing import Any, Callable

from features import FEATURES


class CompileError(Exception):
    pass


DECISIONS = ("approve", "hold", "decline")
REASONS = {
    "as an account takeover": "ACCOUNT_TAKEOVER",
    "as account takeover": "ACCOUNT_TAKEOVER",
    "as mule activity": "MULE_ACTIVITY",
    "as a social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "as social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "as card testing": "CARD_TESTING",
    "as a dormant reactivation": "DORMANT_REACTIVATION",
    "as dormant reactivation": "DORMANT_REACTIVATION",
    "with no fraud reason": "NONE",
}
STOP_TRUE = "do not check any further rules"
STOP_FALSE = "keep checking the rest"

FILLERS = ("then", "also", "just", "simply", "please")
CONTRACTIONS = {
    "it's": "it is",
    "don't": "do not",
    "doesn't": "does not",
}

OUTGOING_WORDS = r"(?:outgoing\s+payments?|transfers?\s*,\s*mfs\s+cash-?outs?\s*,\s*card\s+payments?\s+or\s+bill\s+payments?)"
CARD_WORDS = r"card\s+payments?"
PAYEE_WORDS = r"(?:transfers?|(?:different\s+)?senders?)\s+to\s+(?:this|the)\s+payee"

CARD_COUNT = {
    5: "f.card_cnt_5m",
    10: "f.card_count_10m",
    15: "f.card_txn_15m",
    30: "f.card_30m",
}
PAYERS_COUNT = {15: "f.senders_15m", 30: "f.cp_senders_30m", 60: "f.payers_60m"}

NUMERIC_FACTS = (
    (r"(?:the\s+)?amount", "event.amount"),
    (
        r"(?:the\s+)?customer'?s\s+(?:account\s+age(?:\s+in\s+days)?|age\s+in\s+days)",
        "event.customer.account_age_days",
    ),
    (
        r"(?:the\s+)?days\s+since\s+(?:the\s+)?customer'?s\s+last\s+activity",
        "event.customer.last_active_days",
    ),
    (r"(?:the\s+)?average\s+monthly\s+out", "event.customer.avg_monthly_out"),
    (r"(?:the\s+)?ref\s*seq|reference\s+seq", "event.ref_seq"),
    (r"(?:the\s+)?(?:available\s+balance|account\s+balance)", "account.balance"),
    (r"(?:the\s+)?(?:hour\s+of\s+the\s+event|dhaka\s+hour)", "txn.hour"),
    (
        r"(?:the\s+)?(?:percentage\s+of\s+monthly\s+average|amount\s+percentage|amount\s+penalty(?:\s+percentage)?)",
        "txn.amount_pct_of_monthly_avg",
    ),
    (
        r"(?:the\s+)?(?:days\s+since\s+(?:the\s+)?first\s+payment|first\s+seen\s+days)",
        "counterparty.first_seen_days",
    ),
    (
        r"(?:the\s+)?minutes\s+since\s+(?:the\s+)?beneficiary\s+add",
        "counterparty.mins_since_beneficiary_add",
    ),
)

_UNIT = r"(?:\s+(?:taka|days|minutes|times|payments?))?"
BOUNDARIES = (
    (rf"is\s+(?P<n>\d+){_UNIT}\s+or\s+more", "gte"),
    (rf"is\s+at\s+least\s+(?P<n>\d+){_UNIT}", "gte"),
    (rf"of\s+at\s+least\s+(?P<n>\d+){_UNIT}", "gte"),
    (rf"is\s+no\s+less\s+than\s+(?P<n>\d+){_UNIT}", "gte"),
    (rf"is\s+(?P<n>\d+){_UNIT}\s+or\s+higher", "gte"),
    (rf"is\s+(?P<n>\d+){_UNIT}\s+or\s+less", "lte"),
    (rf"is\s+no\s+more\s+than\s+(?P<n>\d+){_UNIT}", "lte"),
    (rf"is\s+at\s+most\s+(?P<n>\d+){_UNIT}", "lte"),
    (rf"is\s+more\s+than\s+(?P<n>\d+){_UNIT}", "gt"),
    (rf"is\s+less\s+than\s+(?P<n>\d+){_UNIT}", "lt"),
)

ENUM_FACTS = {
    "rail": (
        "event.rail",
        {"rtgs": "RTGS", "npsb": "NPSB", "beftn": "BEFTN", "internal": "INTERNAL"},
    ),
    "segment": (
        "event.customer.segment",
        {
            "elderly": "ELDERLY",
            "student": "STUDENT",
            "salaried": "SALARIED",
            "business": "BUSINESS",
            "expat family": "EXPAT_FAMILY",
            "general": "GENERAL",
        },
    ),
    "age band": (
        "event.customer.age_band",
        {
            "18 to 25": "18-25",
            "26 to 35": "26-35",
            "36 to 45": "36-45",
            "46 to 59": "46-59",
            "60 or more": "60+",
        },
    ),
    "entry mode": (
        "event.entry_mode",
        {"online": "ONLINE", "pos": "POS", "point of sale": "POS"},
    ),
    "verdict": ("event.verdict", {"fraud": "FRAUD", "legit": "LEGIT"}),
}

BOOLEAN_FACTS = {
    r"customer'?s\s+latest\s+login|login\s+succeeded|successful\s+login": "event.success",
    r"(?:it\s+is\s+a\s+transfer\s+to\s+a\s+|a\s+transfer\s+to\s+a\s+)?payee\s+(?:they|this\s+customer)\s+(?:has|have)\s+never\s+paid\s+before|(?:the\s+)?payee\s+is\s+new|new\s+payee": "counterparty.is_new",
    r"geo\s+is\s+home|home\s+geo": "txn.geo_is_home",
    r"(?:payee|counterparty)\s+is\s+(?:a\s+)?confirmed\s+fraud(?:ster)?|confirmed\s+fraud": "counterparty.confirmed_fraud",
}

SUBJECTS = {
    "transfer rail": "event.rail",
    "rail": "event.rail",
    "customer'?s segment": "event.customer.segment",
    "customer segment": "event.customer.segment",
    "segment": "event.customer.segment",
    "customer age band": "event.customer.age_band",
    "age band": "event.customer.age_band",
    "entry mode": "event.entry_mode",
    "verdict": "event.verdict",
    "merchant category": "event.merchant.category",
    "biller category": "event.biller_category",
    "memo": "event.memo",
    "geo": "event.geo",
    "device id": "event.device_id",
    "card id": "event.card_id",
    "source country": "event.source_country",
}
SUBJECT_RE = "|".join(sorted(SUBJECTS, key=len, reverse=True))

EVENT_FACTS = frozenset(
    {
        "event.type",
        "event.amount",
        "event.account_id",
        "event.customer.id",
        "event.customer.segment",
        "event.customer.age_band",
        "event.customer.account_age_days",
        "event.customer.last_active_days",
        "event.customer.avg_monthly_out",
        "event.customer.home_geo",
        "event.geo",
        "event.device_id",
        "event.rail",
        "event.memo",
        "event.counterparty.account_id",
        "event.counterparty.bank",
        "event.counterparty.name",
        "event.counterparty.first_seen",
        "event.agent_id",
        "event.card_id",
        "event.merchant.id",
        "event.merchant.category",
        "event.merchant.country",
        "event.entry_mode",
        "event.biller_category",
        "event.source",
        "event.source_country",
        "event.success",
        "event.old_device_id",
        "event.new_device_id",
        "event.method",
        "event.beneficiary.account_id",
        "event.beneficiary.bank",
        "event.beneficiary.name",
        "event.ref_seq",
        "event.verdict",
    }
)


def canonical(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("’", "'").replace("“", '"').replace("”", '"')
    pieces = re.split(r'("[^"]*")', text)
    for index, piece in enumerate(pieces):
        if index % 2:
            continue
        piece = piece.lower()
        for short, long in CONTRACTIONS.items():
            piece = re.sub(rf"\b{re.escape(short)}\b", long, piece)
        pieces[index] = piece
    text = "".join(pieces)
    text = re.sub(r"\b(?:" + "|".join(FILLERS) + r")\b", " ", text)
    text = re.sub(r"\.\s+", " ", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".").strip()
    return text


normalize = canonical


def _subject_keyword(subject: str) -> str | None:
    for pattern, keyword in SUBJECTS.items():
        if re.fullmatch(pattern, subject):
            return keyword
    return None


def _quoted(text: str) -> list[str]:
    return re.findall(r'"([^"]*)"', text)


def _scalar(text: str) -> Any:
    values = _quoted(text)
    if values:
        return values[0]
    text = text.strip().rstrip(".").strip()
    if text == "true":
        return True
    if text == "false":
        return False
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


ENUM_BY_FACT = {fact: values for fact, values in ENUM_FACTS.values()}


def _enum_value(fact: str, raw: str) -> Any:
    """Map a plain-word enum value to its published spelling (e.g. STUDENT)."""
    value = _scalar(raw)
    values = ENUM_BY_FACT.get(fact)
    if values is None or not isinstance(value, str):
        return value
    if value in values:
        return values[value]
    upper = value.upper()
    return upper if upper in values.values() else value


def _find_all(text: str, needle: str) -> list[int]:
    depth = 0
    quoted = False
    found: list[int] = []
    i = 0
    while i <= len(text) - len(needle):
        char = text[i]
        if char == '"':
            quoted = not quoted
        if not quoted:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif depth == 0 and text.startswith(needle, i):
                found.append(i)
        i += 1
    return found


def _or_filtered(text: str, needle: str) -> list[int]:
    positions = _find_all(text, needle)
    if needle == " or ":
        positions = [
            i
            for i in positions
            if not re.match(r"\s*(?:more|less)\b", text[i + len(needle) :])
        ]
    return positions


def _split_once(text: str, separators: tuple[str, ...]) -> list[str] | None:
    for separator in separators:
        positions = _or_filtered(text, separator)
        if not positions:
            continue
        index = positions[0]
        left = text[:index].strip()
        right = text[index + len(separator) :].strip()
        if left and right:
            return [left, right]
    return None


def _split_all(text: str, separators: tuple[str, ...]) -> list[str]:
    for separator in separators:
        positions = _or_filtered(text, separator)
        if not positions:
            continue
        parts: list[str] = []
        last = 0
        for index in positions:
            part = text[last:index].strip()
            if part:
                parts.append(part)
            last = index + len(separator)
        tail = text[last:].strip()
        if tail:
            parts.append(tail)
        if len(parts) > 1:
            return parts
    return []


def _strip_edges(text: str) -> str:
    text = text.strip().strip(",;:").strip()
    for prefix in (
        "if ",
        "when ",
        "all of these:",
        "any one of these:",
        "three things:",
        "both of these:",
        "both ",
        "either ",
    ):
        if text.startswith(prefix):
            text = text[len(prefix) :].strip()
    text = re.sub(r"^(?:and|but)\s+", "", text.strip(" ,;:"))
    for filler in ("on top of both of those", "on top of that", "both of those"):
        text = text.replace(filler, " ")
    text = re.sub(r"\s+", " ", text).strip(" ,;:")
    return re.sub(r"[\s,]*(?:and|or)[\s,]*$", "", text).strip(" ,;:")


def _flatten(key: str, children: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for child in children:
        if key in child:
            result.extend(child[key])
        else:
            result.append(child)
    return result


# --- shape parsers ------------------------------------------------------------


def shape_count(text: str) -> dict[str, Any] | None:
    kind_patterns = (
        (OUTGOING_WORDS, "outgoing"),
        (r"failed\s+logins?|failed\s+to\s+log\s+in", "failed"),
        (CARD_WORDS, "card"),
        (PAYEE_WORDS, "payee"),
    )
    alternatives = "|".join(pattern for pattern, _ in kind_patterns)
    tail = r"in\s+the\s+(?P<w>\d+)\s+minutes\s+before\s+this\s+(?:one|event)"
    forms = (
        rf"(?:at\s+least\s+)?(?P<before>\d+)(?:\s+or\s+more)?\s+(?P<kind>{alternatives}).*?\s+(?:happened|occurred|were\s+made|took\s+place)\s+{tail}",
        rf"(?:the\s+number\s+of\s+)?(?P<kind>{alternatives}).*?{tail}(?:\s+(?:is|was)\s+(?:at\s+least\s+)?(?P<after>\d+)(?:\s+or\s+more)?)?",
        rf"(?:(?:the|this)\s+(?:account|customer)\s+(?:has\s+already|already)\s+(?:made|sent)\s+|(?:the|this)\s+(?:account|customer)\s+(?:has\s+)?(?:made|sent)\s+|there\s+(?:were|have\s+been)\s+|has\s+already\s+(?:made|sent)\s+)(?:at\s+least\s+)?(?P<before>\d+)(?:\s+or\s+more)?\s+(?P<kind>{alternatives}).*?{tail}",
        rf"(?:the\s+)?customer\s+(?:has\s+|have\s+)?failed\s+to\s+log\s+in\s+(?:at\s+least\s+)?(?P<fail>\d+)(?:\s+or\s+more)?\s+times\s+{tail}",
    )
    for form in forms:
        match = re.fullmatch(form, text)
        if match is None:
            continue
        groups = match.groupdict()
        window = int(groups["w"])
        count = int(
            groups.get("after") or groups.get("before") or groups.get("fail") or 1
        )
        matched = groups.get("kind", "")
        if "failed" in matched or groups.get("fail"):
            kind = "failed"
        elif "card" in matched:
            kind = "card"
        elif "payee" in matched:
            kind = "payee"
        else:
            kind = "outgoing"
        if kind == "outgoing":
            fact = (
                f"f.out_count_{window}m"
                if window in (10, 15, 20, 25, 30)
                else (f"f.out_cnt_{window}m" if window == 60 else None)
            )
        elif kind == "failed":
            fact = f"f.failed_logins_{window}m" if window in (20, 30, 45, 60) else None
        elif kind == "card":
            fact = CARD_COUNT.get(window)
        else:
            fact = PAYERS_COUNT.get(window)
        if fact is None:
            raise CompileError(f"undefined window {window} for {kind}")
        return {"fact": fact, "op": "gte", "value": count}
    return None


def shape_numeric(text: str) -> dict[str, Any] | None:
    sim = re.fullmatch(
        r"(?:the\s+)?(?:(?:customer'?s|their)\s+)?(?:latest\s+)?(?:sim\s+was\s+swapped|sim\s+swap\s+was)\s+(?:no\s+more\s+than\s+)?(?P<n>\d+)\s+minutes\s+ago(?:\s+or\s+less)?",
        text,
    )
    if sim:
        return {
            "fact": "f.mins_since_sim_swap",
            "op": "lte",
            "value": int(sim.group("n")),
        }
    for fact_pattern, fact in NUMERIC_FACTS:
        for boundary_pattern, op in BOUNDARIES:
            match = re.fullmatch(
                rf"{fact_pattern}\s+{boundary_pattern}(?:\s+(?:taka|days|minutes|times))?",
                text,
            )
            if match:
                return {"fact": fact, "op": op, "value": int(match.group("n"))}
    inverted = re.fullmatch(
        r"(?:it\s+has\s+been\s+)?at\s+least\s+(?P<n>\d+)\s+days\s+since\s+(?:the\s+)?customer'?s?\s+(?:has\s+)?first\s+paid\s+(?:this|the)\s+payee",
        text,
    )
    if inverted:
        return {
            "fact": "counterparty.first_seen_days",
            "op": "gte",
            "value": int(inverted.group("n")),
        }
    return None


def shape_membership(text: str) -> dict[str, Any] | None:
    match = re.fullmatch(
        rf"(?:the\s+)?(?P<subject>{SUBJECT_RE})\s+is\s+(?P<op>one\s+of|none\s+of)(?:\s+(?P<v>.*))?",
        text,
    )
    if match:
        subject = _subject_keyword(match.group("subject"))
        if subject is None:
            return None
        op = "in" if match.group("op").startswith("one") else "not_in"
        return {"fact": subject, "op": op, "value": _quoted(match.group("v") or "")}
    match = re.fullmatch(
        r"(?:the\s+)?memo\s+contains\s+any\s+of\s+these,\s+ignoring\s+case:\s*(?P<v>.*)",
        text,
    )
    if match:
        return {
            "fact": "event.memo",
            "op": "contains_any",
            "value": _quoted(match.group("v")),
        }
    match = re.fullmatch(r"(?:the\s+)?memo\s+is\s+(?P<v>.*)", text)
    if match:
        values = _quoted(match.group("v"))
        if len(values) == 1:
            return {"fact": "event.memo", "op": "eq", "value": values[0]}
    return None


def shape_missing_neq(text: str) -> dict[str, Any] | None:
    match = re.fullmatch(
        rf"(?:the\s+)?(?P<subject>{SUBJECT_RE})\s+is\s+missing(?:\s+or\s+null)?", text
    )
    if match:
        subject = _subject_keyword(match.group("subject"))
        if subject is None:
            return None
        return {"fact": subject, "op": "is_missing", "value": None}
    match = re.fullmatch(
        rf"(?:the\s+)?(?P<subject>{SUBJECT_RE})\s+is\s+(?:not\s+equal\s+to|something\s+other\s+than|not)\s+(?P<v>.*)",
        text,
    )
    if match:
        subject = _subject_keyword(match.group("subject"))
        if subject is None:
            return None
        return {
            "fact": subject,
            "op": "neq",
            "value": _enum_value(subject, match.group("v")),
        }
    return None


def shape_boolean(text: str) -> dict[str, Any] | None:
    for pattern, fact in BOOLEAN_FACTS.items():
        match = re.fullmatch(
            rf"(?:the\s+)?(?:{pattern})\s+is\s+(?P<v>true|false)", text
        )
        if match:
            return {"fact": fact, "op": "eq", "value": match.group("v") == "true"}
        if re.fullmatch(rf"(?:the\s+)?(?:{pattern})", text):
            return {"fact": fact, "op": "eq", "value": True}
    match = re.fullmatch(r"it\s+is\s+(?P<v>true|false)", text)
    if match:
        return {
            "fact": "event.success",
            "op": "eq",
            "value": match.group("v") == "true",
        }
    return None


def shape_enum(text: str) -> dict[str, Any] | None:
    generic = re.fullmatch(
        rf"(?:the\s+)?(?P<subject>{SUBJECT_RE})\s+is\s+(?P<v>.+)", text
    )
    if generic:
        fact = _subject_keyword(generic.group("subject"))
        values = ENUM_BY_FACT.get(fact) if fact else None
        if values:
            raw = generic.group("v").strip()
            if not raw.startswith("not "):
                if raw in values:
                    if fact == "event.customer.age_band" and raw == "60 or more":
                        return {"fact": fact, "op": "in", "value": [values[raw]]}
                    return {"fact": fact, "op": "eq", "value": values[raw]}
                if raw.upper() in values.values():
                    return {"fact": fact, "op": "eq", "value": raw.upper()}
    for subject, (fact, values) in ENUM_FACTS.items():
        for phrase, value in values.items():
            if re.fullmatch(
                rf"(?:the\s+)?(?:transfer\s+rail|{subject}|customer)\s+is\s+not\s+{phrase}",
                text,
            ):
                if subject == "age band" and phrase == "60 or more":
                    return {"fact": fact, "op": "not_in", "value": [value]}
                return {"fact": fact, "op": "neq", "value": value}
            patterns = (
                rf"(?:the\s+)?{phrase}\s+(?:customers?|transfers?|payments?)",
                rf"(?:sent|paid)\s+by\s+{phrase}",
                rf"(?:the\s+)?(?:transfer|payment|transaction)\s+(?:was\s+)?(?:sent|paid)\s+by\s+{phrase}",
                rf"used\s+{phrase}",
                rf"aged\s+{phrase}",
                rf"{subject}\s+{phrase}",
                rf"(?:the\s+)?customer\s+is\s+{phrase}",
                rf"(?:the\s+)?(?:customer|transaction)\s+is\s+(?:for\s+an?\s+)?{phrase}\s+(?:customer|transfer|payment)",
                rf"(?:this|the)\s+(?:transaction|transfer|payment)\s+is\s+for\s+an?\s+{phrase}\s+(?:customer|transfer|payment)",
                rf"(?:the\s+)?customer\s+is\s+aged\s+{phrase}",
            )
            for pattern in patterns:
                if re.fullmatch(pattern, text):
                    if subject == "age band" and phrase == "60 or more":
                        return {"fact": fact, "op": "in", "value": [value]}
                    return {"fact": fact, "op": "eq", "value": value}
    return None


SHAPES = (
    shape_count,
    shape_numeric,
    shape_membership,
    shape_missing_neq,
    shape_boolean,
    shape_enum,
)


def parse_condition(text: str) -> dict[str, Any]:
    pre = re.sub(r"^(?:if|when)\s+", "", text.strip())
    for marker in ("any one of these:", "any of these:"):
        if pre.startswith(marker):
            rest = pre[len(marker) :]
            parts = _split_all(rest, (" or ",))
            if not parts:
                parts = _split_all(rest, (", and ", ", "))
            return {"any": _flatten("any", [parse_condition(x) for x in parts])}
    for marker in ("all of these:", "both of these:", "three things:"):
        if pre.startswith(marker):
            rest = pre[len(marker) :]
            parts = _split_all(rest, (", and ", " and ", ", "))
            return {"all": _flatten("all", [parse_condition(x) for x in parts])}
    text = _strip_edges(text)
    unquoted = re.sub(r'"[^"]*"', "", text)
    if re.search(
        r"\b(?:over|above|under|below|up to|within|between|around|about)\s+-?\d+",
        unquoted,
    ):
        raise CompileError(f"banned boundary wording: {text}")
    if not text:
        raise CompileError("empty condition")
    if text.startswith("it is not the case that "):
        return {"not": parse_condition(text[len("it is not the case that ") :])}
    if text == "all of an empty list of conditions are met, which is always true":
        return {"all": []}
    if text in (
        "any one of an empty list of conditions, which is never true",
        "one of an empty list of conditions, which is never true",
    ):
        return {"any": []}

    leaf = None
    for shape in SHAPES:
        leaf = shape(text)
        if leaf is not None:
            break
    if leaf is not None:
        return leaf

    both = _split_once(text, (" both ",))
    if both:
        left, right = both
        right = re.sub(r"^and\s+", "", right)
        return {"all": _flatten("all", [parse_condition(left), parse_condition(right)])}

    either = _split_once(text, (" either ",))
    if either:
        left, right = either
        parts = _split_once(right, (" or ",))
        if not parts:
            raise CompileError("either without or")
        top = parse_condition(left)
        options = {"any": _flatten("any", [parse_condition(part) for part in parts])}
        if "all" in top:
            # "A, B, and either C or D" nests the choice under the conjunction.
            return {"all": top["all"] + [options]}
        return {"any": _flatten("any", [top, options])}

    parts = _split_all(text, (", and ", " and ", ", "))
    if len(parts) > 1:
        return {"all": _flatten("all", [parse_condition(part) for part in parts])}

    parts = _split_all(text, (" or ",))
    if len(parts) > 1:
        return {"any": _flatten("any", [parse_condition(part) for part in parts])}

    raise CompileError(f"cannot compile condition: {text}")


def parse_outcome(text: str) -> tuple[dict[str, Any], str]:
    unquoted = re.sub(r'"[^"]*"', '""', text)
    decisions = [
        match.group(0)
        for word in DECISIONS
        for match in re.finditer(rf"\b{word}\b", unquoted)
    ]
    if len(decisions) != 1:
        raise CompileError(f"expected exactly one decision, found {decisions}")
    reason = None
    for phrase, code in REASONS.items():
        if phrase in text:
            reason = code
            break
    if reason is None:
        raise CompileError("missing reason phrase")
    stops = [phrase for phrase in (STOP_TRUE, STOP_FALSE) if phrase in text]
    if len(stops) != 1:
        raise CompileError("stop phrase must appear exactly once")
    then: dict[str, Any] = {"decision": decisions[0].upper(), "reason": reason}
    if "freeze the account" in text:
        then["freeze"] = True
    return then, stops[0]


def strip_outcome(text: str, stop_phrase: str) -> str:
    text = re.sub(
        r"\b(?:approve|hold|decline)\b(?:\s+it)?(?:\s+for\s+the\s+analysts)?", "", text
    )
    for phrase in REASONS:
        text = text.replace(phrase, "")
    text = text.replace("freeze the account", "").replace(stop_phrase, "")
    text = re.sub(r"\bonce\s+that\s+matches\b", "", text)
    text = text.replace("when three things come together:", "")
    text = re.sub(r"\s+", " ", text).strip().rstrip(".").strip()
    while True:
        stripped = re.sub(r"[\s,]*(?:and|or)[\s,]*$", "", text).strip(" ,;:")
        if stripped == text:
            break
        text = stripped
    text = re.sub(r"^(?:and|or)\s+", "", text).strip(" ,;:")
    text = re.sub(r"^(?:only\s+)?(?:if|when)\s+", "", text).strip()
    return text.strip(" ,;:")


def compile_ruleset(ruleset_json: Any) -> list[dict[str, Any]]:
    if not isinstance(ruleset_json, dict) or not isinstance(
        ruleset_json.get("rules"), list
    ):
        raise CompileError("ruleset must hold a rules list")
    entries = [rule for rule in ruleset_json["rules"] if rule.get("enabled")]
    entries.sort(key=lambda rule: (int(rule["priority"]), rule["id"]))
    compiled: list[dict[str, Any]] = []
    for rule in entries:
        text = canonical(rule["text"])
        then, stop_phrase = parse_outcome(text)
        condition = strip_outcome(text, stop_phrase)
        when = parse_condition(condition)
        facts: list[str] = []
        condition_facts(when, facts)
        unknown = [
            name for name in facts if name not in FEATURES and name not in EVENT_FACTS
        ]
        if unknown:
            raise CompileError(f"unknown fact {unknown[0]}")
        compiled.append(
            {
                "id": rule["id"],
                "when": when,
                "then": then,
                "stop": stop_phrase == STOP_TRUE,
            }
        )
    return compiled


def condition_facts(node: dict[str, Any], found: list[str]) -> None:
    if "fact" in node:
        if node["fact"] not in found:
            found.append(node["fact"])
        return
    for key in ("all", "any"):
        for child in node.get(key, []):
            condition_facts(child, found)
    if "not" in node:
        condition_facts(node["not"], found)


def used_facts(compiled: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for rule in compiled:
        condition_facts(rule["when"], names)
    return names


def _same_type(left: Any, right: Any) -> bool:
    return type(left) is type(right)


def _normalize_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).lower()


def leaf_true(fact: Any, op: str, value: Any) -> bool:
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op in ("eq", "neq"):
        if not _same_type(fact, value):
            return False
        equal = fact == value
        return equal if op == "eq" else not equal
    if op in ("gt", "gte", "lt", "lte"):
        if isinstance(fact, bool) or not isinstance(fact, (int, float)):
            return False
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return {
            "gt": fact > value,
            "gte": fact >= value,
            "lt": fact < value,
            "lte": fact <= value,
        }[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        if not value:
            return op == "not_in"
        comparable = [item for item in value if _same_type(fact, item)]
        if not comparable:
            return False
        equal = any(fact == item for item in comparable)
        return equal if op == "in" else not equal
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        haystack = _normalize_key(fact)
        return any(
            isinstance(item, str) and _normalize_key(item) in haystack for item in value
        )
    return False


def condition_true(node: dict[str, Any], facts: dict[str, Any]) -> bool:
    if "fact" in node:
        return leaf_true(facts.get(node["fact"]), node["op"], node["value"])
    if "all" in node:
        return all(condition_true(child, facts) for child in node["all"])
    if "any" in node:
        return any(condition_true(child, facts) for child in node["any"])
    if "not" in node:
        return not condition_true(node["not"], facts)
    return False


def combine_matches(
    matches: list[dict[str, Any]], default: dict[str, str]
) -> dict[str, Any]:
    if not matches:
        return {
            "decision": default["decision"],
            "reason_codes": [default["reason"]],
            "matched_rules": [],
            "freeze": False,
        }
    rank = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
    decision = max(matches, key=lambda r: rank[r["then"]["decision"]])["then"][
        "decision"
    ]
    reason_codes = [
        rule["then"]["reason"]
        for rule in matches
        if rule["then"]["decision"] == decision
    ]
    if len(reason_codes) > 1:
        reason_codes = [code for code in reason_codes if code != "NONE"] or ["NONE"]
    freeze = decision == "DECLINE" and any(
        rule["then"].get("freeze", False)
        for rule in matches
        if rule["then"]["decision"] == "DECLINE"
    )
    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": [rule["id"] for rule in matches],
        "freeze": freeze,
    }


def evaluate_compiled(
    compiled: list[dict[str, Any]],
    default: dict[str, str],
    history: list[dict[str, Any]],
    event: dict[str, Any],
    session: dict[str, Any],
) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for name in used_facts(compiled):
        if name.startswith("event."):
            value: Any = event
            for part in name.split(".")[1:]:
                if not isinstance(value, dict) or part not in value:
                    value = None
                    break
                value = value[part]
            facts[name] = value
        else:
            function = FEATURES.get(name)
            facts[name] = (
                None if function is None else function(history, event, session)
            )
    matches: list[dict[str, Any]] = []
    for rule in compiled:
        if condition_true(rule["when"], facts):
            matches.append(rule)
            if rule["stop"]:
                break
    result = combine_matches(matches, default)
    result["facts"] = {
        name: value for name, value in facts.items() if not name.startswith("event.")
    }
    return result
