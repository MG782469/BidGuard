"""Field matching: identifier format checks and legal-name comparison after normalisation.

Matching is a separate stage from compliance. Its output (match / ambiguous / conflict) feeds the rule engine as
flags; it never turns into a pass on its own.
"""

import re
from difflib import SequenceMatcher

GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
CIN = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")
UDYAM = re.compile(r"^UDYAM-[A-Z]{2}-\d{2}-\d{7}$")
EPFO = re.compile(r"^[A-Z]{5}\d{7,10}$")

FORMATS = {"GST": GSTIN, "MCA": CIN, "UDYAM": UDYAM, "EPFO": EPFO}

_SUFFIXES = {
    "private limited": "pvt ltd", "pvt. ltd.": "pvt ltd", "pvt. ltd": "pvt ltd", "(p) ltd": "pvt ltd",
    "p. ltd": "pvt ltd", "limited": "ltd", "ltd.": "ltd", "company": "co", "co.": "co", "&": "and",
    "enterprises": "enterprise", "technologies": "technology", "industries": "industry",
}
_TITLES = re.compile(r"\b(m/s\.?|messrs\.?|shri|smt\.?)\s+", re.IGNORECASE)


def normalise_name(name: str) -> str:
    s = _TITLES.sub("", name or "").lower().strip()
    for long, short in sorted(_SUFFIXES.items(), key=lambda kv: -len(kv[0])):
        s = re.sub(rf"(?<![a-z]){re.escape(long)}(?![a-z])", short, s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(s.split())


def name_similarity(a: str, b: str) -> float:
    na, nb = normalise_name(a), normalise_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jaccard = len(ta & tb) / len(ta | tb)
    return round(max(ratio, jaccard), 3)


def pan_of_gstin(gstin: str) -> str | None:
    return gstin[2:12] if GSTIN.match(gstin or "") else None
