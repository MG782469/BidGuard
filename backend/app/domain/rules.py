"""Compliance-as-Code: the rule grammar and the deterministic evaluator.

Grammar: a leaf {"field", "op", "value"?, "source"?} or the combinators {"all": [...]}, {"any": [...]}, {"not": {...}}.

Evaluation is three-valued (pass / fail / unknown) and every leaf also reports flags: why its result cannot be
trusted on its own (low OCR confidence, source unavailable, ambiguous name, missing evidence, suspected prompt
injection) or that it conflicts with an authorised source (discrepancy). Only the leaves that decide a combinator's
result pass their flags up, so an irrelevant shaky value never blocks a clear verdict.

Mapping to the five states (see `to_state`):
  discrepancy among deciding flags -> DISCREPANCY
  unknown, or any uncertainty flag among deciding leaves -> MANUAL_REVIEW
  pass -> VERIFIED, fail -> NON_COMPLIANT
A match is never a pass by itself: `verified` passes only when the record matches AND its status at the source is
Active on the rule's as-of date.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.domain.states import RequirementState, SourceCheckStatus, Tier, TIER_STRENGTH

OPERATORS = {"exists", "==", "!=", ">=", "<=", ">", "<", "in", "before", "after", "verified"}
_NO_VALUE = {"exists", "verified"}
SOURCES = {"GST", "MCA", "UDYAM", "EPFO", "DIGILOCKER"}

UNCERTAIN = {"low_confidence", "source_unavailable", "ambiguous_name", "missing", "injection_suspected",
             "stale_source", "unread_evidence"}


class RuleExpressionError(ValueError):
    pass


def parse_expression(node: Any) -> None:
    """Raises RuleExpressionError when the expression is not well-formed."""
    if not isinstance(node, dict):
        raise RuleExpressionError("Each rule node must be a JSON object.")
    for combinator in ("all", "any"):
        if combinator in node:
            children = node[combinator]
            if not isinstance(children, list) or not children:
                raise RuleExpressionError(f"'{combinator}' requires a non-empty array.")
            for child in children:
                parse_expression(child)
            return
    if "not" in node:
        parse_expression(node["not"])
        return
    fld = node.get("field")
    if not isinstance(fld, str) or not fld.strip():
        raise RuleExpressionError("Leaf node requires a non-empty 'field'.")
    op = node.get("op")
    if not isinstance(op, str) or op.strip().lower() not in OPERATORS:
        raise RuleExpressionError(f"Unknown operator '{op}'.")
    op = op.strip().lower()
    if op not in _NO_VALUE and "value" not in node:
        raise RuleExpressionError(f"Operator '{op}' requires a 'value'.")
    if op == "in" and not isinstance(node.get("value"), list):
        raise RuleExpressionError("Operator 'in' requires an array 'value'.")
    if op == "verified" and str(node.get("source", "")).upper() not in SOURCES:
        raise RuleExpressionError("Operator 'verified' requires 'source' to be one of GST, MCA, Udyam, EPFO.")


def validate_expression(node: Any) -> list[str]:
    try:
        parse_expression(node)
        return []
    except RuleExpressionError as exc:
        return [str(exc)]


# ---------------------------------------------------------------- facts


@dataclass
class Fact:
    value: str
    confidence: float = 1.0
    tier: str = Tier.T3
    flags: set[str] = field(default_factory=set)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceFact:
    status: str  # SourceCheckStatus
    identifier: str
    registered_name: str | None = None
    history: list[dict[str, str]] = field(default_factory=list)  # [{"status": "Active", "from": "2019-04-01"}, ...]
    flags: set[str] = field(default_factory=set)
    evidence: dict[str, Any] = field(default_factory=dict)

    def status_on(self, day: date) -> str | None:
        current = None
        for entry in sorted(self.history, key=lambda e: e["from"]):
            if parse_date(entry["from"]) and parse_date(entry["from"]) <= day:
                current = entry["status"]
        return current


@dataclass
class FactSet:
    values: dict[str, Fact]
    sources: dict[str, SourceFact]
    variables: dict[str, str]

    def value(self, key: str) -> Fact | None:
        return self.values.get(key) or next((v for k, v in self.values.items() if k.lower() == key.lower()), None)

    def source(self, name: str) -> SourceFact | None:
        return next((v for k, v in self.sources.items() if k.upper() == name.upper()), None)


@dataclass
class Result:
    outcome: str  # pass | fail | unknown
    flags: set[str]
    explanation: str
    evidence: list[dict[str, Any]]
    tiers: set[str]


@dataclass(frozen=True)
class Policy:
    min_confidence: float = 0.6


def evaluate(expression: dict, facts: FactSet, as_of: date, policy: Policy = Policy()) -> Result:
    try:
        parse_expression(expression)
    except RuleExpressionError as exc:
        return Result("unknown", {"missing"}, f"Invalid rule expression: {exc}", [], set())
    return _eval(expression, facts, as_of, policy)


def _eval(node: dict, facts: FactSet, as_of: date, policy: Policy) -> Result:
    if "all" in node:
        return _combine([_eval(c, facts, as_of, policy) for c in node["all"]], require_all=True)
    if "any" in node:
        return _combine([_eval(c, facts, as_of, policy) for c in node["any"]], require_all=False)
    if "not" in node:
        r = _eval(node["not"], facts, as_of, policy)
        flipped = {"pass": "fail", "fail": "pass"}.get(r.outcome, r.outcome)
        return Result(flipped, r.flags, f"NOT ({r.explanation})", r.evidence, r.tiers)
    return _leaf(node, facts, as_of, policy)


def _combine(results: list[Result], *, require_all: bool) -> Result:
    outcomes = [r.outcome for r in results]
    decisive = "fail" if require_all else "pass"
    if decisive in outcomes:
        outcome = decisive
        deciding = [r for r in results if r.outcome == decisive]
    elif "unknown" in outcomes:
        outcome = "unknown"
        deciding = [r for r in results if r.outcome == "unknown"]
    else:
        outcome = "pass" if require_all else "fail"
        deciding = results
    # A clean decisive child settles the result on its own; flags only matter if every decisive child is shaky.
    if outcome == decisive and any(not (r.flags & (UNCERTAIN | {"discrepancy"})) for r in deciding):
        deciding = [r for r in deciding if not (r.flags & (UNCERTAIN | {"discrepancy"}))]
    flags = set().union(*(r.flags for r in deciding)) if deciding else set()
    evidence = [e for r in results for e in r.evidence]
    return Result(outcome, flags, "; ".join(r.explanation for r in results), _dedupe(evidence),
                  set().union(*(r.tiers for r in results)))


def _dedupe(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for item in items:
        key = repr(sorted(item.items()))
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _fact_flags(fact: Fact, policy: Policy) -> set[str]:
    flags = set(fact.flags)
    if fact.confidence < policy.min_confidence:
        flags.add("low_confidence")
    return flags


def _leaf(node: dict, facts: FactSet, as_of: date, policy: Policy) -> Result:
    key, op = node["field"].strip(), node["op"].strip().lower()
    fact = facts.value(key)
    evidence = [fact.evidence] if fact and fact.evidence else []
    tiers = {fact.tier} if fact else set()

    if op == "verified":
        source = facts.source(str(node.get("source")))
        if source is None:
            return Result("unknown", {"missing"}, f"{key}: no {node.get('source')} source check available",
                          evidence, tiers)
        evidence = evidence + ([source.evidence] if source.evidence else [])
        flags = set(source.flags) | (_fact_flags(fact, policy) if fact else set())
        name = source.evidence.get("source", node.get("source"))
        match source.status:
            case SourceCheckStatus.UNAVAILABLE:
                return Result("unknown", flags | {"source_unavailable"},
                              f"{key}: {name} source unavailable and no fresh cached record", evidence, tiers)
            case SourceCheckStatus.NOT_FOUND:
                reason = source.evidence.get("reason")
                return Result("fail", flags | {"discrepancy"},
                              f"{key} {source.identifier}: {reason}" if reason
                              else f"{key} {source.identifier} not found at {name}", evidence, tiers)
            case SourceCheckStatus.CONFLICT:
                return Result("fail", flags | {"discrepancy"},
                              f"{key} {source.identifier}: record at {name} belongs to "
                              f"'{source.registered_name}', which conflicts with the bidder", evidence, tiers)
            case SourceCheckStatus.NAME_AMBIGUOUS:
                return Result("unknown", flags | {"ambiguous_name"},
                              f"{key} {source.identifier}: name at {name} ('{source.registered_name}') is an "
                              f"uncertain match", evidence, tiers)
        status = source.status_on(as_of)
        tiers = tiers | {Tier.T1}
        if status == "Active":
            return Result("pass", flags, f"{key} {source.identifier} matches {name}; status on "
                                         f"{as_of.isoformat()}: Active", evidence, tiers)
        return Result("fail", flags, f"{key} {source.identifier} matches {name}, but status on "
                                     f"{as_of.isoformat()}: {status or 'not registered yet'}", evidence, tiers)

    has_value = fact is not None and fact.value.strip() != ""
    if not has_value:
        return Result("unknown", {"missing"}, f"{key} not found in the submitted evidence", evidence, tiers)
    flags = _fact_flags(fact, policy)
    actual = fact.value.strip()
    if op == "exists":
        return Result("pass", flags, f"{key} present ({actual})", evidence, tiers)

    if op == "in":
        options = []
        for item in node["value"]:
            resolved = _resolve(item, facts)
            if resolved is None:
                return Result("unknown", flags | {"missing"}, f"Unknown tender variable {item}", evidence, tiers)
            options.append(resolved)
        ok = any(_equal(actual, o) for o in options)
        return Result("pass" if ok else "fail", flags, f"{key} is {actual}; required one of [{', '.join(options)}]",
                      evidence, tiers)

    expected = _resolve(node["value"], facts)
    if expected is None:
        return Result("unknown", flags | {"missing"}, f"Unknown tender variable {node['value']}", evidence, tiers)
    described = f"{key} is {actual}; required {op} {expected}"
    passed: bool | None
    if op == "==":
        passed = _equal(actual, expected)
    elif op == "!=":
        passed = not _equal(actual, expected)
    elif op in (">=", "<=", ">", "<"):
        a, e = parse_number(actual), parse_number(expected)
        passed = None if a is None or e is None else {">=": a >= e, "<=": a <= e, ">": a > e, "<": a < e}[op]
    else:  # before / after
        a, e = parse_date(actual), parse_date(expected)
        passed = None if a is None or e is None else (a < e if op == "before" else a > e)
    if passed is None:
        return Result("unknown", flags | {"low_confidence"}, f"{described} (values not comparable)", evidence, tiers)
    return Result("pass" if passed else "fail", flags, described, evidence, tiers)


def _resolve(value: Any, facts: FactSet) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        if value.startswith("$"):
            name = value[1:]
            return next((v for k, v in facts.variables.items() if k.lower() == name.lower()), None)
        return value
    return str(value)


def _equal(a: str, b: str) -> bool:
    na, nb = parse_number(a), parse_number(b)
    if na is not None and nb is not None:
        return na == nb
    return a.strip().lower() == b.strip().lower()


def parse_number(raw: str) -> float | None:
    cleaned = raw.replace(",", "").replace("₹", "").strip()
    for prefix in ("Rs.", "Rs", "INR"):
        if cleaned.lower().startswith(prefix.lower()):
            cleaned = cleaned[len(prefix):].strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%dT%H:%M:%S",
                 "%B %d, %Y", "%b %d, %Y", "%B %d %Y")


def parse_date(raw: str | date | None) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = " ".join(str(raw).strip().split())
    s = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)  # 31st December 2027
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        return None


# ---------------------------------------------------------------- verdict


def to_state(result: Result) -> RequirementState:
    if "discrepancy" in result.flags:
        return RequirementState.DISCREPANCY
    if result.outcome == "unknown" or result.flags & UNCERTAIN:
        return RequirementState.MANUAL_REVIEW
    return RequirementState.VERIFIED if result.outcome == "pass" else RequirementState.NON_COMPLIANT


def strongest_tier(tiers: set[str]) -> str | None:
    return max(tiers, key=lambda t: TIER_STRENGTH[Tier(t)]) if tiers else None


def fields_of(node: dict) -> list[str]:
    if "all" in node or "any" in node:
        return [f for c in node.get("all", node.get("any", [])) for f in fields_of(c)]
    if "not" in node:
        return fields_of(node["not"])
    return [node["field"]]
