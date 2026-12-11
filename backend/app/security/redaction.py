"""PII redaction before any text reaches the LLM, with a local map to restore placeholders in its output.

Statutory identifiers are extracted deterministically by regex on our side, so the model never needs to see them.
"""

import re
from dataclasses import dataclass, field

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GSTIN", re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")),
    ("CIN", re.compile(r"\b[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b")),
    ("UDYAM", re.compile(r"\bUDYAM-[A-Z]{2}-\d{2}-\d{7}\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}\s?\d{4}\s?\d{4}\b")),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("ACCOUNT", re.compile(r"(?i)\b(?:a/?c|account)\s*(?:no\.?|number)?\s*[:\-]?\s*(\d{9,18})\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")),
]


@dataclass
class Redaction:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)

    def restore(self, value: str) -> str:
        for placeholder, original in self.mapping.items():
            value = value.replace(placeholder, original)
        return value


def redact(text: str) -> Redaction:
    mapping: dict[str, str] = {}
    reverse: dict[str, str] = {}
    counters: dict[str, int] = {}

    def substitute(kind: str, match: re.Match[str]) -> str:
        original = match.group(1) if match.groups() else match.group(0)
        if original not in reverse:
            counters[kind] = counters.get(kind, 0) + 1
            placeholder = f"[{kind}_{counters[kind]}]"
            reverse[original] = placeholder
            mapping[placeholder] = original
        return match.group(0).replace(original, reverse[original])

    for kind, pattern in _PATTERNS:
        text = pattern.sub(lambda m, k=kind: substitute(k, m), text)
    return Redaction(text, mapping)


def contains_pii(text: str) -> bool:
    return any(p.search(text) for _, p in _PATTERNS)
