"""Offline entity extraction: regexes for Indian statutory identifiers and common bid-document facts."""

import re

from app.ai.extraction_types import ExtractedField
from app.ai.parsing import AMOUNT_PATTERN, parse_amount, parse_date

GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
CIN = re.compile(r"\b[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b")
UDYAM = re.compile(r"\bUDYAM-[A-Z]{2}-\d{2}-\d{7}\b")
PAN_LABELLED = re.compile(r"\bPAN\b\s*(?:No\.?|Number)?\s*[:\-]?\s*([A-Z]{5}\d{4}[A-Z])\b")
EPFO = re.compile(r"\b(?:EPFO?|PF)\s*(?:Establishment\s*)?(?:Code|ID|Reg(?:istration)?\.?\s*No\.?)\s*[:\-]?\s*([A-Za-z]{5}\d{7,10})\b",
                  re.IGNORECASE)
_FY = r"(20\d{2})\s*[-–/]\s*(\d{2,4})"
# "FY 2021-22 ... Rs 45 lakh", also when a table puts the amount on the next line.
TURNOVER_YEAR = re.compile(r"(?:FY\s*|Financial\s+Year\s*)?" + _FY + r"[^\d\n]{0,40}?\n?[^\d\n]{0,12}?" + AMOUNT_PATTERN,
                           re.IGNORECASE)
# "Rs 45,00,000 in 2021-22": the amount comes first (prose certificates).
TURNOVER_AMOUNT_FIRST = re.compile(AMOUNT_PATTERN + r"\s+(?:in|for|during)\s+(?:the\s+)?(?:FY|financial\s+year)?\s*" + _FY,
                                   re.IGNORECASE)
# A table or form that states the unit once in a heading: "Turnover (Rs. in lakh)" then "2021-22: 45".
TURNOVER_UNIT = re.compile(r"(?:turnover|revenue|receipts|sales)[^\n]{0,60}?(?:Rs\.?|INR|₹)?\s*in\s+"
                           r"(lakhs?|lacs?|crores?|Rs\.?|INR|₹|rupees)", re.IGNORECASE)
TURNOVER_BARE = re.compile(_FY + r"\s*[:\-–|]?\s*((?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?)(?![\d,/\-])")
TURNOVER_AVG = re.compile(r"average\s+(?:annual\s+)?turnover[^\n]{0,80}?" + AMOUNT_PATTERN, re.IGNORECASE)
EXPERIENCE = (
    re.compile(r"(\d{1,2})\s*\+?\s*years?\s+of\s+(?:\w+\s+)?experience", re.IGNORECASE),
    re.compile(r"experience\s+of\s+(\d{1,2})\s*\+?\s*years?", re.IGNORECASE),
)
# Weaker forms, only on a line (or label line plus the next line) that talks about experience or similar work.
EXPERIENCE_CONTEXT = re.compile(r"experience|similar\s+(?:goods|supplies|supply|items|orders|works?)|in\s+business|"
                                r"track\s+record", re.IGNORECASE)
EXPERIENCE_WEAK = (
    re.compile(r"(?:past|last|over)\s+(?:a\s+period\s+of\s+)?(\d{1,2})\s*(?:\(\w+\)\s*)?\+?\s*(?:years?|yrs)\b",
               re.IGNORECASE),
    re.compile(r"(?:^|[:\-\s])(\d{1,2})\s*\+?\s*(?:years?|yrs)\b", re.IGNORECASE),
    re.compile(r"years?\b[^\n\d]{0,40}?[:\-]\s*(\d{1,2})\b", re.IGNORECASE),
)
ISO_9001 = re.compile(r"ISO\s*9001", re.IGNORECASE)
CERT_NUMBER = re.compile(r"(?:Certificate|Cert\.?)\s*(?:Reg(?:istration)?\.?\s*)?(?:No\.?|Number)?\s*[:\-]?\s*"
                         r"([A-Za-z0-9][A-Za-z0-9\-/]{2,})", re.IGNORECASE)
EXPIRY = re.compile(
    r"(?:Valid\s*(?:Until|Till|Upto|up\s*to|through)|Validity|Expiry\s*(?:Date)?|Expires\s*(?:on)?|Date\s+of\s+Expiry)"
    r"\s*[:\-]?\s*"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}|"
    r"[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE)
OEM = re.compile(r"(?:OEM|Manufacturer'?s?)\s+Authori[sz]ation|Authori[sz]ation\s+(?:Form|Certificate|Letter)", re.IGNORECASE)
EMD = re.compile(r"\bEMD\b|Earnest\s+Money|Bid\s+Security", re.IGNORECASE)
PAYMENT = re.compile(r"\b(?:paid|deposited|remitted|submitted|UTR|transaction|receipt|RTGS|NEFT|IMPS|demand\s+draft|DD\s+No|"
                     r"bank\s+guarantee|ref(?:erence)?\.?\s*(?:No\.?)?\s*[:\-]?\s*[A-Z0-9]{6,})\b", re.IGNORECASE)
NOT_PAID = re.compile(r"\b(?:exempt\w*|not\s+(?:paid|submitted|deposited|enclosed)|to\s+be\s+(?:paid|submitted)|"
                      r"waive\w*|nil|pending)\b", re.IGNORECASE)
_NAME_LABEL = (r"(?:Legal\s+Name(?:\s+of\s+(?:the\s+)?Business)?|Trade\s+Name|Name\s+of\s+(?:the\s+)?"
               r"(?:Firm|Bidder|Bidding\s+Firm|Company|Enterprise|Entity|Organi[sz]ation|Applicant|Tenderer))")
# Label then value on the same line ("Legal Name: X") or, in a table, on the next line.
LEGAL_NAME = re.compile(_NAME_LABEL + r"[ \t.]*[:\-]?[ \t]*(?:\n[ \t]*)?([A-Za-z][^\n]{2,119})", re.IGNORECASE)
# "M/s X holding ..." in prose letters.
MS_NAME = re.compile(r"\bM/s\.?\s+([A-Z][A-Za-z0-9&.'()\- ]{2,80}?)(?=\s+(?:holding|having|and|is|was|bearing|with|"
                     r"of|has|for)\b|\s*[,;(\n]|$)")
_NOT_A_NAME = re.compile(r"^(?:type|registration|address|gstin|pan|date|enterprise|of)\b", re.IGNORECASE)


class _Collector:
    """Keeps the best (highest-confidence, then earliest) value per key."""

    def __init__(self) -> None:
        self.fields: dict[str, ExtractedField] = {}

    def add(self, key: str, value: str, confidence: float, page: int, source: str | None = None) -> None:
        current = self.fields.get(key)
        if current is None or confidence > current.confidence:
            self.fields[key] = ExtractedField(key, value, confidence, page, source=source or value)


def extract_entities(pages: list[str]) -> list[ExtractedField]:
    out = _Collector()
    turnover_by_year: dict[int, tuple[int, int, str]] = {}

    for index, text in enumerate(pages, start=1):
        if not text or not text.strip():
            continue

        for m in GSTIN.finditer(text):
            out.add("gstin", m.group(0), 0.95, index)
            out.add("pan", m.group(0)[2:12], 0.6, index)  # a GSTIN embeds the holder's PAN
        for m in LEGAL_NAME.finditer(text):
            value = m.group(1).strip(" .:-")
            if not _NOT_A_NAME.match(value):
                out.add("legal.name", value, 0.9, index)
                break
        if m := MS_NAME.search(text):
            out.add("legal.name", m.group(1).strip(" ."), 0.75, index, m.group(0))
        if m := PAN_LABELLED.search(text):
            out.add("pan", m.group(1), 0.9, index)
        if m := CIN.search(text):
            out.add("cin", m.group(0), 0.95, index)
        if m := UDYAM.search(text):
            out.add("udyam", m.group(0), 0.95, index)
        if m := EPFO.search(text):
            out.add("epfo", m.group(1).upper(), 0.85, index)

        yearly: list[tuple[str, str, int | None, str]] = []  # (FY start, FY end, amount, source)
        if first := list(TURNOVER_AMOUNT_FIRST.finditer(text)):
            yearly = [(m.group(3), m.group(4), parse_amount(m.group(1), m.group(2)), m.group(0)) for m in first]
        elif listed := list(TURNOVER_YEAR.finditer(text)):
            yearly = [(m.group(1), m.group(2), parse_amount(m.group(3), m.group(4)), m.group(0)) for m in listed]
        elif unit := TURNOVER_UNIT.search(text):
            word = unit.group(1).lower().rstrip(".")
            unit_name = None if word in ("rs", "inr", "₹", "rupees") else word
            yearly = [(m.group(1), m.group(2), parse_amount(m.group(3), unit_name), m.group(0))
                      for m in TURNOVER_BARE.finditer(text[unit.start():])]
        for start_s, end, amount, source in yearly:
            start = int(start_s)
            year = int(end) if len(end) == 4 else (start // 100) * 100 + int(end)
            if amount is not None and year == start + 1:
                turnover_by_year[year] = (amount, index, source)
                out.add(f"turnover.fy{year}", str(amount), 0.85, index, source)
        if m := TURNOVER_AVG.search(text):
            amount = parse_amount(m.group(1), m.group(2))
            if amount is not None:
                out.add("turnover.avg3y", str(amount), 0.85, index, m.group(0))

        for pattern in EXPERIENCE:
            if m := pattern.search(text):
                out.add("experience.years", m.group(1), 0.75, index, m.group(0))
                break
        else:
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if not EXPERIENCE_CONTEXT.search(line):
                    continue
                window = line if re.search(r"\d", line) else line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
                found = next((m for p in EXPERIENCE_WEAK if (m := p.search(window))), None)
                if found and 0 < int(found.group(1)) < 60:
                    out.add("experience.years", found.group(1), 0.7, index, found.group(0))
                    break

        if ISO_9001.search(text):
            pos = 0  # overlapping search: "Certificate\nCertificate No: X" must still reach X
            while m := CERT_NUMBER.search(text, pos):
                value = m.group(1).upper().rstrip(".,)")
                if re.search(r"\d", value) and not re.match(r"^(?:ISO|9001|\d{4}$)", value):
                    out.add("iso9001.number", value, 0.85, index)
                    break
                pos = m.start() + 1
            if (m := EXPIRY.search(text)) and (iso := parse_date(m.group(1))):
                out.add("iso9001.expiry", iso, 0.85, index, m.group(1))

        if m := OEM.search(text):
            out.add("oem.authorization", "yes", 0.7, index, m.group(0))

        lines = text.splitlines()
        for i, line in enumerate(lines):
            if not EMD.search(line):
                continue
            window = " ".join(lines[i:i + 5])  # a table puts amount and mode on the following lines
            if NOT_PAID.search(window):
                break
            if paid := PAYMENT.search(window):
                out.add("emd.paid", "yes", 0.7, index, EMD.search(line).group(0) + " | " + paid.group(0))
                break

    # Derive the three-year average when the document lists yearly turnover but no average.
    if "turnover.avg3y" not in out.fields and len(turnover_by_year) >= 3:
        latest = sorted(turnover_by_year)[-3:]
        average = sum(turnover_by_year[y][0] for y in latest) // 3
        out.add("turnover.avg3y", str(average), 0.8, turnover_by_year[latest[-1]][1],
                " | ".join(turnover_by_year[y][2] for y in latest))

    return list(out.fields.values())
