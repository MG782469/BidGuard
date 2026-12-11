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


_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# State and UT codes in use (01-38) plus 97 (Other Territory), as issued by the GST Network.
_GST_STATES = {f"{n:02d}" for n in range(1, 39)} | {"97"}
# Fourth character of a PAN: the holder's type (P person, C company, H HUF, F firm, A AOP, T trust, B BOI,
# L local authority, J artificial juridical person, G government).
PAN_HOLDER_TYPES = set("PCHFATBLJG")


def gstin_check_digit(first14: str) -> str:
    """The GSTN check character: a mod-36 Luhn variant over the first 14 characters."""
    total = 0
    for i, ch in enumerate(first14):
        product = _GST_CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GST_CHARS[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    """Why a GSTIN cannot be genuine, checked offline before any registry call; None when it could be."""
    g = (gstin or "").strip().upper()
    if not GSTIN.match(g):
        return "Identifier format is invalid"
    if g[:2] not in _GST_STATES:
        return f"State code {g[:2]} does not exist"
    if g[5] not in PAN_HOLDER_TYPES:
        return f"PAN inside the GSTIN has an invalid holder type '{g[5]}'"
    if gstin_check_digit(g[:14]) != g[14]:
        return "Check digit is wrong: this is not a valid GSTIN (often a typo or an altered certificate)"
    return None


def pan_problem(pan: str) -> str | None:
    p = (pan or "").strip().upper()
    if not PAN.match(p):
        return "PAN format is invalid"
    if p[3] not in PAN_HOLDER_TYPES:
        return f"PAN holder type '{p[3]}' does not exist"
    return None


def pan_of_gstin(gstin: str) -> str | None:
    return gstin[2:12] if GSTIN.match(gstin or "") else None
