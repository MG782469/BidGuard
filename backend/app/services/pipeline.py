"""The processing pipeline. Each stage is a separate, idempotent function so it can run as its own queued job:

Tender:  extract_tender (OCR queue) -> draft_rules (LLM queue)
Bid:     extract_bid (OCR queue) -> verify_bid (verify queue) -> evaluate_bid (verify queue)

Any stage that cannot finish marks the tender/bid Failed with a reason; nothing is silently passed.
"""

import logging
import time
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.adapters import sources as src
from app.ai import gateway
from app.ai.embeddings import chunk_pages, embed
from app.ai.heuristic_entities import extract_entities as heuristic_entities
from app.ai.heuristic_rules import extract_rules as heuristic_rules
from app.ai.text_extraction import ocr_confidence
from app.config import settings
from app.domain import rules as engine
from app.domain import scoring
from app.domain.matching import FORMATS, gstin_problem, name_similarity, pan_of_gstin
from app.domain.states import (BidStatus, RequirementState, Role, RuleStatus, SourceCheckStatus, TenderStatus, Tier,
                               check_bid_transition, check_requirement_transition, check_tender_transition)
from app.models import (Bid, Chunk, Document, ExtractedField, ExtractionCache, Notification, Organization, RequirementResult, Rule,
                        SourceCache, SourceCheck, Tender, User, utcnow)
from app.security.crypto import decrypt_text
from app.services import audit, documents

log = logging.getLogger(__name__)

IDENTIFIER_SOURCES = (("gstin", "GST"), ("cin", "MCA"), ("udyam", "Udyam"), ("epfo", "EPFO"))
_PROFILE_IDS = {"gstin": "gstin", "cin": "cin", "udyam": "udyam_number", "epfo": "epfo_code"}


# ---------------------------------------------------------------- helpers


def _tender_status(tender: Tender, target: str) -> None:
    check_tender_transition(tender.status, target)
    tender.status = target


def _bid_status(bid: Bid, target: str) -> None:
    check_bid_transition(bid.status, target)
    bid.status = target


def _notify(db: Session, user_ids: list[str], kind: str, message: str, ref: str | None) -> None:
    for uid in user_ids:
        db.add(Notification(user_id=uid, type=kind, message=message, reference_id=ref))


def _org_users(db: Session, org_id: str) -> list[str]:
    return list(db.execute(select(User.id).where(User.org_id == org_id, User.is_active)).scalars())


def _officers(db: Session) -> list[str]:
    return list(db.execute(select(User.id).where(User.role.in_([Role.OFFICER, Role.ADMIN]),
                                                 User.is_active)).scalars())


def _index_chunks(db: Session, doc: Document, pages: list[str], tender_id: str, bid_id: str | None,
                  org_id: str | None) -> None:
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    for page, passage in chunk_pages(pages):
        db.add(Chunk(tender_id=tender_id, bid_id=bid_id, org_id=org_id, document_id=doc.id, page=page,
                     text=passage, embedding=embed(passage)))


# ---------------------------------------------------------------- tender


def extract_tender(db: Session, tender_id: str) -> None:
    tender = db.get(Tender, tender_id)
    doc = db.get(Document, tender.tender_document_id) if tender and tender.tender_document_id else None
    if tender is None or doc is None or tender.status != TenderStatus.EXTRACTING:
        return
    try:
        text = documents.read_text(db, doc)
        if not any(p.strip() for p in text.pages):
            raise ValueError("No readable text in the tender document (scanned without OCR available?).")
        _index_chunks(db, doc, text.pages, tender.id, None, None)
        doc.extraction_status = "Completed"
        db.commit()
    except Exception as exc:  # noqa: BLE001 - recorded on the tender, never swallowed silently
        db.rollback()
        _fail_tender(db, tender_id, f"Text extraction failed: {exc}")
        raise


def draft_rules(db: Session, tender_id: str) -> None:
    tender = db.get(Tender, tender_id)
    if tender is None or tender.status != TenderStatus.EXTRACTING:
        return
    doc = db.get(Document, tender.tender_document_id)
    try:
        text = documents.read_text(db, doc)
        drafts = gateway.draft_rules(text.pages) if gateway.enabled() else None
        engine_name = "llm"
        if not drafts:
            drafts, engine_name = heuristic_rules(text.pages), "heuristic"
        # Re-drafting replaces earlier AI drafts but never an approved rule or one the officer wrote.
        existing = {r.code: r for r in db.execute(select(Rule).where(Rule.tender_id == tender.id)).scalars()}
        for code, rule in existing.items():
            if rule.status == RuleStatus.AI_DRAFT and rule.drafted_by != "officer":
                db.delete(rule)
        db.flush()
        kept = {c for c, r in existing.items() if r.status == RuleStatus.APPROVED or r.drafted_by == "officer"}
        added = 0
        for d in drafts:
            if d.code in kept:
                continue
            db.add(Rule(tender_id=tender.id, code=d.code, title=d.title, category=d.category,
                        is_mandatory=d.is_mandatory, weight=d.weight, expression=d.expression,
                        source_clause=d.source_clause, source_page=d.source_page, exemption_kind=d.exemption_kind,
                        status=RuleStatus.AI_DRAFT, drafted_by=engine_name))
            added += 1
        tender.extraction_engine = engine_name
        tender.failure_reason = None
        flags = doc.injection_flags or []
        _tender_status(tender, TenderStatus.RULES_EXTRACTED)
        audit.record(db, None, "tender.rules_drafted", "Tender", tender.id,
                     {"engine": engine_name, "drafted": added, "injectionFlags": flags})
        _notify(db, [tender.created_by] if tender.created_by else _officers(db), "RulesReady",
                f"{added} draft requirement(s) for {tender.gem_bid_number} are ready for review"
                + (f" (document flagged: {', '.join(flags)})" if flags else ""), tender.id)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _fail_tender(db, tender_id, f"Requirement drafting failed: {exc}")
        raise


def _fail_tender(db: Session, tender_id: str, reason: str) -> None:
    tender = db.get(Tender, tender_id)
    if tender and tender.status == TenderStatus.EXTRACTING:
        tender.status = TenderStatus.DRAFT
        tender.failure_reason = reason[:1000]
        audit.record(db, None, "tender.extraction_failed", "Tender", tender.id, {"reason": reason[:300]})
        db.commit()


# ---------------------------------------------------------------- bid: extraction


def _tier_for(doc: Document) -> str:
    if (doc.doc_type or "").lower() in ("declaration", "self-declaration", "undertaking"):
        return Tier.T4
    if doc.signed:
        return Tier.T2
    return Tier.T3


def extract_bid(db: Session, bid_id: str) -> None:
    bid = db.get(Bid, bid_id)
    if bid is None or bid.status != BidStatus.EXTRACTING:
        return
    try:
        db.execute(delete(ExtractedField).where(ExtractedField.bid_id == bid.id))
        docs = list(db.execute(select(Document).where(Document.bid_id == bid.id)).scalars())
        for doc in docs:
            text = documents.read_text(db, doc)
            fields = heuristic_entities(text.pages)
            engine_name = "heuristic"
            if gateway.enabled():
                llm_fields = gateway.extract_fields(text.pages, doc.doc_type)
                if llm_fields:
                    by_key = {f.key: f for f in fields}
                    for f in llm_fields:  # identifiers stay regex-only; the LLM fills the descriptive facts
                        if f.key not in by_key or f.confidence > by_key[f.key].confidence:
                            by_key[f.key] = f
                    fields, engine_name = list(by_key.values()), "llm+regex"
            for f in fields:
                if f.page in text.ocr_pages:
                    # OCR can misread a digit with no other sign of trouble. A value counts only if every word it
                    # was read from was read with high confidence; otherwise an officer checks that page.
                    word_conf = ocr_confidence(text.ocr_words.get(f.page), f.source or f.value)
                    if word_conf is not None and word_conf < settings.ocr_word_min_confidence:
                        f.confidence = min(f.confidence, settings.ocr_min_confidence * word_conf / 100)
                db.add(ExtractedField(document_id=doc.id, bid_id=bid.id, org_id=bid.org_id, key=f.key,
                                      value=f.value, confidence=f.confidence, page=f.page,
                                      bbox=documents.locate(db, doc, f.page, f.value) if f.page not in text.ocr_pages
                                      else None,
                                      tier=_tier_for(doc), engine=engine_name))
            _index_chunks(db, doc, text.pages, bid.tender_id, bid.id, bid.org_id)
            doc.extraction_status = "Completed"
        _bid_status(bid, BidStatus.VERIFYING)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        fail_bid(db, bid_id, f"Document extraction failed: {exc}")
        raise


# ---------------------------------------------------------------- bid: source verification


def _lookup(db: Session, source: str, identifier: str, freshness_days: int) -> tuple[str, src.SourceRecord | None, bool]:
    """Returns (status, record, from_cache) where status is Found / NotFound / Unavailable."""
    breaker = src.BREAKERS[source.upper()]
    cache = db.get(SourceCache, (source, identifier))
    if breaker.allow():
        try:
            record = src.adapter(source).lookup(identifier)
            breaker.record(True)
            if record is None:
                return "NotFound", None, False
            if cache is None:
                db.add(SourceCache(source=source, identifier=identifier, record=record.to_json(), fetched_at=utcnow()))
            else:
                cache.record, cache.fetched_at = record.to_json(), utcnow()
            return "Found", record, False
        except src.SourceUnavailable as exc:
            breaker.record(False)
            log.warning("%s unavailable: %s", source, exc)
    if cache is not None and utcnow() - cache.fetched_at <= timedelta(days=freshness_days):
        return "Found", src.SourceRecord.from_json(cache.record), True
    return "Unavailable", None, False


def verify_bid(db: Session, bid_id: str) -> None:
    bid = db.get(Bid, bid_id)
    if bid is None or bid.status != BidStatus.VERIFYING:
        return
    try:
        tender = db.get(Tender, bid.tender_id)
        org = db.get(Organization, bid.org_id)
        db.execute(delete(SourceCheck).where(SourceCheck.bid_id == bid.id))
        fields, _ = _best_fields(db, bid.id)
        doc_name = fields["legal.name"].value if "legal.name" in fields else None
        for key, source in IDENTIFIER_SOURCES:
            identifier = (fields[key].value if key in fields else getattr(org, _PROFILE_IDS[key])) or ""
            identifier = identifier.strip().upper()
            if not identifier:
                continue
            check = SourceCheck(bid_id=bid.id, org_id=bid.org_id, source=source, identifier=identifier,
                                as_of_date=tender.bid_end_date)
            offline_problem = (gstin_problem(identifier) if source.upper() == "GST"
                               else None if FORMATS[source.upper()].match(identifier) else "Identifier format is invalid")
            if offline_problem:
                # Caught offline, before any registry call: a malformed or mistyped identifier is never "verified".
                check.status = SourceCheckStatus.NOT_FOUND
                check.record = {"reason": offline_problem}
            else:
                found, record, from_cache = _lookup(db, source, identifier, tender.freshness_days)
                check.from_cache = from_cache
                if found == "Unavailable":
                    check.status = SourceCheckStatus.UNAVAILABLE
                elif found == "NotFound":
                    check.status = SourceCheckStatus.NOT_FOUND
                else:
                    score = max(name_similarity(record.legal_name, org.legal_name),
                                name_similarity(record.legal_name, doc_name) if doc_name else 0.0)
                    check.registered_name, check.name_score, check.record = record.legal_name, score, record.to_json()
                    check.status = (SourceCheckStatus.MATCH if score >= settings.name_match_accept
                                    else SourceCheckStatus.CONFLICT if score < settings.name_match_reject
                                    else SourceCheckStatus.NAME_AMBIGUOUS)
                    check.status_as_of = engine.SourceFact(check.status, identifier,
                                                           history=record.history).status_on(tender.bid_end_date)
            db.add(check)
        _bid_status(bid, BidStatus.EVALUATING)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        fail_bid(db, bid_id, f"Source verification failed: {exc}")
        raise


# ---------------------------------------------------------------- bid: evaluation


def _best_fields(db: Session, bid_id: str) -> tuple[dict[str, ExtractedField], dict[str, set[str]]]:
    """Highest-confidence value per key, plus every document that supplied each key."""
    best: dict[str, ExtractedField] = {}
    sources: dict[str, set[str]] = {}
    for f in db.execute(select(ExtractedField).where(ExtractedField.bid_id == bid_id)).scalars():
        sources.setdefault(f.key, set()).add(f.document_id)
        if f.key not in best or f.confidence > best[f.key].confidence:
            best[f.key] = f
    return best, sources


def _unreliable_pages(db: Session, docs) -> list[str]:
    out = []
    for d in docs:
        cached = db.get(ExtractionCache, (d.sha256, "text"))
        if cached is None:
            continue
        ocr = set(cached.result.get("ocrPages", []))
        for number, text in enumerate(cached.result.get("pages", []), start=1):
            if number in ocr or len(text.strip()) < 20:
                out.append(f"{d.file_name} p.{number}")
    return out


def build_facts(db: Session, bid: Bid, tender: Tender, org: Organization) -> engine.FactSet:
    docs = {d.id: d for d in db.execute(select(Document).where(Document.bid_id == bid.id)).scalars()}
    values: dict[str, engine.Fact] = {
        "org.legalName": engine.Fact(org.legal_name, 1.0, Tier.T4),
        "org.category": engine.Fact(org.category, 1.0, Tier.T4),
        "org.isStartup": engine.Fact("true" if org.is_startup else "false", 1.0, Tier.T4),
    }
    for key, attr in _PROFILE_IDS.items():
        if getattr(org, attr):
            values[f"org.{key}"] = engine.Fact(getattr(org, attr), 1.0, Tier.T4)
            values[key] = engine.Fact(getattr(org, attr), 1.0, Tier.T4, evidence={
                "kind": "profile", "key": key, "value": getattr(org, attr), "tier": Tier.T4})

    best, supplied_by = _best_fields(db, bid.id)
    for key, f in best.items():
        doc = docs.get(f.document_id)
        # If any document that supplied this field carries injection signals, the field is suspect even when a
        # clean document gives the same value: the poisoned one was trying to influence it.
        poisoned = any(docs[d].injection_flags for d in supplied_by[key] if d in docs)
        flags = {"injection_suspected"} if poisoned else set()
        values[key] = engine.Fact(f.value, f.confidence, f.tier, flags, {
            "kind": "document", "key": key, "value": f.value, "confidence": round(f.confidence, 3),
            "documentId": f.document_id, "fileName": doc.file_name if doc else None, "page": f.page,
            "boundingBox": f.bbox, "tier": f.tier})

    # Field matching: a document that contradicts the bidder's own profile is a discrepancy, not a pass.
    profile_pan = decrypt_text(org.pan_enc)
    for key, attr in _PROFILE_IDS.items():
        doc_fact, profile_value = values.get(key), getattr(org, attr)
        if doc_fact and doc_fact.evidence.get("kind") == "document" and profile_value \
                and doc_fact.value.strip().upper() != profile_value.strip().upper():
            doc_fact.flags.add("discrepancy")
            doc_fact.evidence["note"] = f"Profile has {profile_value}"
    # Unread evidence: if part of the bid could not be read reliably (a page without a text layer that OCR could not
    # read, or a page that only OCR read), a document there may carry an identifier that contradicts the profile.
    # An identifier known only from the profile is then not enough for a pass: an officer looks at those pages.
    unread = _unreliable_pages(db, docs.values())
    if unread:
        for key in _PROFILE_IDS:
            fact = values.get(key)
            if fact is not None and fact.evidence.get("kind") == "profile":
                fact.flags.add("unread_evidence")
                fact.evidence["note"] = ("Taken from the profile; these pages could not be read reliably: "
                                         + ", ".join(unread[:5]) + (" ..." if len(unread) > 5 else ""))

    gst = values.get("gstin")
    if gst and pan_of_gstin(gst.value.upper()) and pan_of_gstin(gst.value.upper()) != profile_pan.upper():
        gst.flags.add("discrepancy")
        gst.evidence["note"] = "PAN inside the GSTIN differs from the bidder's PAN"
    name = values.get("legal.name")
    if name and name_similarity(name.value, org.legal_name) < settings.name_match_reject:
        name.flags.add("discrepancy")
        name.evidence["note"] = f"Name differs from the bidder's legal name '{org.legal_name}'"

    if "turnover.avg3y" not in values:
        years = sorted(((k[len("turnover.fy"):], v) for k, v in values.items() if k.startswith("turnover.fy")),
                       reverse=True)[:3]
        nums = [engine.parse_number(v.value) for _, v in years]
        if len(years) == 3 and all(n is not None for n in nums):
            weakest = max(v.tier for _, v in years)  # "T4" > "T3": a derived value is only as strong as its inputs
            average = str(int(sum(nums) / 3))
            values["turnover.avg3y"] = engine.Fact(
                average, min(v.confidence for _, v in years), weakest, set().union(*(v.flags for _, v in years)),
                {"kind": "derived", "key": "turnover.avg3y", "value": average,
                 "from": ["turnover.fy" + y for y, _ in years], "tier": weakest})

    sources: dict[str, engine.SourceFact] = {}
    for c in db.execute(select(SourceCheck).where(SourceCheck.bid_id == bid.id)).scalars():
        sources[c.source.upper()] = engine.SourceFact(
            c.status, c.identifier, c.registered_name, (c.record or {}).get("history", []), set(), {
                "kind": "registry", "source": c.source, "identifier": c.identifier, "status": c.status,
                "registeredName": c.registered_name, "nameScore": c.name_score, "statusOnDate": c.status_as_of,
                "asOfDate": c.as_of_date.isoformat(), "checkedAt": c.checked_at.isoformat(),
                "fromCache": c.from_cache, "reason": (c.record or {}).get("reason"), "tier": Tier.T1})

    variables = {"bidEndDate": tender.bid_end_date.isoformat(), "estimatedValue": str(tender.estimated_value),
                 "emdAmount": str(tender.emd_amount)}
    return engine.FactSet(values, sources, variables)


def _as_of(rule: Rule, tender: Tender) -> date:
    if not rule.as_of or rule.as_of == "$bidEndDate":
        return tender.bid_end_date
    return engine.parse_date(rule.as_of) or tender.bid_end_date


def evaluate_bid(db: Session, bid_id: str, started: float | None = None) -> None:
    bid = db.get(Bid, bid_id)
    if bid is None or bid.status != BidStatus.EVALUATING:
        return
    try:
        tender = db.get(Tender, bid.tender_id)
        org = db.get(Organization, bid.org_id)
        facts = build_facts(db, bid, tender, org)
        policy = engine.Policy(min_confidence=settings.ocr_min_confidence)
        udyam = facts.source("UDYAM")
        udyam_active = bool(udyam and udyam.status == SourceCheckStatus.MATCH
                            and udyam.status_on(tender.bid_end_date) == "Active")
        existing = {r.rule_id: r for r in db.execute(
            select(RequirementResult).where(RequirementResult.bid_id == bid.id)).scalars()}
        approved = list(db.execute(select(Rule).where(Rule.tender_id == tender.id,
                                                      Rule.status == RuleStatus.APPROVED)).scalars())
        items: list[scoring.Item] = []
        for rule in approved:
            row = existing.get(rule.id) or RequirementResult(bid_id=bid.id, org_id=bid.org_id, rule_id=rule.id,
                                                             state=RequirementState.PENDING, flags=[], evidence=[])
            as_of = _as_of(rule, tender)
            result = engine.evaluate(rule.expression, facts, as_of, policy)
            state = engine.to_state(result)
            reason = scoring.exemption(rule.exemption_kind, org.category, org.is_startup, udyam_active,
                                       org.udyam_number, org.dpiit_number)
            exempted = reason is not None and state != RequirementState.VERIFIED
            if exempted:
                state = RequirementState.VERIFIED
            check_requirement_transition(row.state, state, via_rule_engine=True)
            row.state, row.exempted = state, exempted
            row.flags = sorted(result.flags)
            row.tier = engine.strongest_tier(result.tiers)
            row.evidence = result.evidence
            row.as_of_date = as_of
            row.explanation = _explain(state, result, reason if exempted else None, as_of)
            row.override_state = row.override_reason = row.overridden_by = row.overridden_at = None
            row.evaluated_at = utcnow()
            db.add(row)
            items.append(scoring.Item(rule.code, rule.title, rule.is_mandatory, rule.weight, state, row.tier,
                                      result.explanation))
        stale = [r for rid, r in existing.items() if rid not in {x.id for x in approved}]
        for r in stale:
            db.delete(r)
        apply_summary(bid, items)
        _bid_status(bid, BidStatus.UNDER_REVIEW)
        if started is not None:
            bid.processing_ms = int((time.perf_counter() - started) * 1000)
        elif bid.submitted_at is not None:  # queued run: wall time since submission, queue wait included
            bid.processing_ms = int((utcnow() - bid.submitted_at).total_seconds() * 1000)
        audit.record(db, None, "bid.evaluated", "Bid", bid.id, {
            "score": bid.overall_score, "suggested": bid.suggested_decision, "risk": bid.risk_level,
            "states": {i.code: i.state for i in items}, "simulation": bid.is_simulation})
        _notify(db, _org_users(db, bid.org_id), "BidEvaluated",
                f"{'Pre-flight check' if bid.is_simulation else 'Bid'} for {tender.gem_bid_number} evaluated: "
                f"score {bid.overall_score}, suggested {bid.suggested_decision}", bid.id)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        fail_bid(db, bid_id, f"Evaluation failed: {exc}")
        raise


def apply_summary(bid: Bid, items: list[scoring.Item]) -> None:
    bid.overall_score = scoring.score(items)
    bid.suggested_decision = scoring.suggested_decision(items)
    bid.risk_level, bid.risk_reasons = scoring.risk(items)


_STATE_TEXT = {
    RequirementState.VERIFIED: "Requirement met",
    RequirementState.NON_COMPLIANT: "Requirement not met",
    RequirementState.DISCREPANCY: "Evidence conflicts with the authorised source or the bidder's profile",
    RequirementState.MANUAL_REVIEW: "Cannot be decided automatically; officer review needed",
}
_FLAG_TEXT = {
    "low_confidence": "a value was read with low OCR confidence",
    "source_unavailable": "the authorised source was unavailable",
    "ambiguous_name": "the registered name is an uncertain match",
    "missing": "evidence is missing",
    "injection_suspected": "a document contains text that looks like instructions to an AI system",
    "discrepancy": "evidence conflicts with another record",
}


def _explain(state: str, result: engine.Result, exemption_reason: str | None, as_of: date) -> str:
    """Grounded explanation: built only from the evidence chain, never generated free-form."""
    parts = [f"{_STATE_TEXT.get(state, state)} (evaluated as of {as_of.isoformat()})."]
    if exemption_reason:
        parts.append(exemption_reason + ".")
    reasons = [_FLAG_TEXT[f] for f in sorted(result.flags) if f in _FLAG_TEXT]
    if reasons and state != RequirementState.VERIFIED:
        parts.append("Because " + "; ".join(reasons) + ".")
    parts.append("Checks: " + result.explanation + ".")
    return " ".join(parts)


def fail_bid(db: Session, bid_id: str, reason: str) -> None:
    bid = db.get(Bid, bid_id)
    if bid and bid.status in (BidStatus.EXTRACTING, BidStatus.VERIFYING, BidStatus.EVALUATING):
        bid.status = BidStatus.FAILED
        bid.failure_reason = reason[:1000]
        audit.record(db, None, "bid.processing_failed", "Bid", bid.id, {"reason": reason[:300]})
        _notify(db, _org_users(db, bid.org_id), "ProcessingFailed", f"Bid processing failed: {reason[:200]}", bid.id)
        db.commit()


def process_bid_inline(db: Session, bid_id: str) -> None:
    started = time.perf_counter()
    extract_bid(db, bid_id)
    verify_bid(db, bid_id)
    evaluate_bid(db, bid_id, started)


def process_tender_inline(db: Session, tender_id: str) -> None:
    extract_tender(db, tender_id)
    draft_rules(db, tender_id)
