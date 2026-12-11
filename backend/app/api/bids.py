"""Bids, bidder pre-flight, evidence report, officer overrides and decisions, and the copilot."""

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import dto
from app.api.tenders import load_tender
from app.db import get_db
from app.domain import scoring
from app.domain.states import (BidStatus, InvalidTransition, RequirementState, TenderStatus, check_bid_transition,
                               check_requirement_transition)
from app.models import (Bid, Document, Organization, RequirementResult, Rule, SourceCheck, Tender, utcnow)
from app.security.deps import Caller, any_user, bidder_only, officer_only
from app.security.ratelimit import limiter
from app.security.uploads import RejectedUpload
from app.services import audit, copilot, documents, storage
from app.services.pipeline import apply_summary
from app.workers.celery_app import enqueue_bid

router = APIRouter(tags=["bids"])


def load_bid(db: Session, bid_id: str, caller: Caller) -> Bid:
    """Officers never see bidder pre-flights; bidders only see their own organisation's bids."""
    bid = db.get(Bid, bid_id)
    if bid is None:
        raise HTTPException(404, "Bid not found.")
    if caller.is_officer and bid.is_simulation:
        raise HTTPException(404, "Bid not found.")
    if not caller.is_officer and bid.org_id != caller.org_id:
        raise HTTPException(404, "Bid not found.")
    return bid


def _view(db: Session, bid: Bid) -> dict:
    return dto.bid(bid, db.get(Tender, bid.tender_id), db.get(Organization, bid.org_id))


def _new_bid(db: Session, tender_id: str, caller: Caller, simulation: bool) -> Bid:
    tender = load_tender(db, tender_id, caller)
    if tender.status != TenderStatus.PUBLISHED:
        raise HTTPException(409, "This tender is not open for bids.")
    if caller.org_id is None:
        raise HTTPException(409, "Your account has no organisation.")
    if not simulation:
        existing = db.execute(select(Bid).where(Bid.tender_id == tender.id, Bid.org_id == caller.org_id,
                                                Bid.is_simulation.is_(False))).scalar_one_or_none()
        if existing is not None:
            return existing
    bid = Bid(tender_id=tender.id, org_id=caller.org_id, is_simulation=simulation)
    db.add(bid)
    db.flush()
    audit.record(db, caller.id, "bid.simulation_created" if simulation else "bid.created", "Bid", bid.id,
                 {"tenderId": tender.id})
    db.commit()
    return bid


@router.post("/api/tenders/{tender_id}/bids")
def create_bid(tender_id: str, caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> dict:
    return _view(db, _new_bid(db, tender_id, caller, simulation=False))


@router.post("/api/tenders/{tender_id}/simulate")
def simulate(tender_id: str, caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> dict:
    """Bidder pre-flight: the same rules and checks, visible only to the bidder."""
    return _view(db, _new_bid(db, tender_id, caller, simulation=True))


@router.get("/api/bids/mine")
def my_bids(caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> list[dict]:
    bids = db.execute(select(Bid).where(Bid.org_id == caller.org_id).order_by(Bid.created_at.desc())).scalars()
    return [_view(db, b) for b in bids]


@router.get("/api/bids/{bid_id}")
def get_bid(bid_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> dict:
    return _view(db, load_bid(db, bid_id, caller))


@router.post("/api/bids/{bid_id}/documents", dependencies=[Depends(limiter("upload"))])
async def upload_bid_document(bid_id: str, file: UploadFile = File(...), docType: str | None = Form(None),  # noqa: N803
                              caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    if bid.status != BidStatus.UPLOADED:
        raise HTTPException(409, "Documents can only be added before the bid is submitted.")
    data = await file.read()
    try:
        doc = documents.store(db, file_name=file.filename or "document.pdf", data=data, uploaded_by=caller.id,
                              tender_id=bid.tender_id, bid_id=bid.id, org_id=bid.org_id,
                              doc_type=(docType or "").strip()[:60] or None)
    except RejectedUpload as exc:
        audit.record(db, caller.id, "upload.rejected", "Bid", bid.id, {"reason": str(exc)})
        db.commit()
        raise HTTPException(422, str(exc)) from exc
    audit.record(db, caller.id, "bid.document_uploaded", "Bid", bid.id, {"documentId": doc.id, "sha256": doc.sha256})
    db.commit()
    return dto.document(doc)


@router.post("/api/bids/{bid_id}/submit")
def submit(bid_id: str, background: BackgroundTasks, caller: Caller = Depends(bidder_only),
           db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    if not db.execute(select(Document.id).where(Document.bid_id == bid.id)).first():
        raise HTTPException(409, "Upload at least one document first.")
    try:
        check_bid_transition(bid.status, BidStatus.EXTRACTING)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    bid.status, bid.submitted_at, bid.failure_reason = BidStatus.EXTRACTING, utcnow(), None
    audit.record(db, caller.id, "bid.submitted", "Bid", bid.id, {"simulation": bid.is_simulation})
    db.commit()
    background.add_task(enqueue_bid, bid.id)
    return _view(db, bid)


@router.get("/api/bids/{bid_id}/report")
def report(bid_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    tender = db.get(Tender, bid.tender_id)
    rows = db.execute(select(RequirementResult, Rule).join(Rule, Rule.id == RequirementResult.rule_id)
                      .where(RequirementResult.bid_id == bid.id).order_by(Rule.code)).all()
    reqs = [dto.requirement(r, rl) for r, rl in rows]
    items = [scoring.Item(rl.code, rl.title, rl.is_mandatory, rl.weight, r.effective_state, r.tier, r.explanation)
             for r, rl in rows]
    docs = db.execute(select(Document).where(Document.bid_id == bid.id).order_by(Document.created_at)).scalars()
    checks = db.execute(select(SourceCheck).where(SourceCheck.bid_id == bid.id).order_by(SourceCheck.source)).scalars()
    counts = {s.value: 0 for s in RequirementState}
    for r in reqs:
        counts[r["effectiveState"]] += 1
    return {"bid": _view(db, bid), "tender": dto.tender(tender), "documents": [dto.document(d) for d in docs],
            "verifications": [dto.source_check(c) for c in checks], "evaluations": reqs, "stateCounts": counts,
            "fixes": scoring.fix_list(items) if not caller.is_officer else []}


@router.put("/api/bids/{bid_id}/evaluations/{evaluation_id}/override")
def override(bid_id: str, evaluation_id: str, body: dto.OverrideBody, caller: Caller = Depends(officer_only),
             db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    if bid.status != BidStatus.UNDER_REVIEW:
        raise HTTPException(409, "Overrides are only possible while the bid is under review.")
    row = db.get(RequirementResult, evaluation_id)
    if row is None or row.bid_id != bid.id:
        raise HTTPException(404, "Requirement result not found.")
    try:
        check_requirement_transition(row.state, body.state, via_rule_engine=False)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    before = row.effective_state
    row.override_state, row.override_reason = body.state, body.reason.strip()
    row.overridden_by, row.overridden_at = caller.id, utcnow()
    _resummarise(db, bid)
    audit.record(db, caller.id, "requirement.overridden", "Bid", bid.id, {
        "requirementId": row.id, "engineState": row.state, "before": before, "after": body.state,
        "reason": row.override_reason})
    db.commit()  # the override, the new summary and the audit event commit together
    return _view(db, bid)


def _resummarise(db: Session, bid: Bid) -> None:
    rows = db.execute(select(RequirementResult, Rule).join(Rule, Rule.id == RequirementResult.rule_id)
                      .where(RequirementResult.bid_id == bid.id)).all()
    apply_summary(bid, [scoring.Item(rl.code, rl.title, rl.is_mandatory, rl.weight, r.effective_state, r.tier,
                                     r.explanation) for r, rl in rows])


@router.post("/api/bids/{bid_id}/decision")
def decide(bid_id: str, body: dto.DecisionBody, caller: Caller = Depends(officer_only),
           db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    try:
        check_bid_transition(bid.status, BidStatus.DECIDED)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    bid.status, bid.decision, bid.decision_remarks = BidStatus.DECIDED, body.decision, body.remarks.strip()
    bid.decided_by, bid.decided_at = caller.id, utcnow()
    audit.record(db, caller.id, "bid.decided", "Bid", bid.id, {
        "decision": bid.decision, "suggested": bid.suggested_decision, "followedSuggestion":
        bid.decision == bid.suggested_decision, "remarks": bid.decision_remarks, "score": bid.overall_score})
    from app.services.pipeline import _notify, _org_users
    _notify(db, _org_users(db, bid.org_id), "BidDecided", f"Decision recorded on your bid: {bid.decision}", bid.id)
    db.commit()
    return _view(db, bid)


@router.post("/api/bids/{bid_id}/copilot", dependencies=[Depends(limiter("copilot"))])
def ask_copilot(bid_id: str, body: dto.CopilotBody, caller: Caller = Depends(any_user),
                db: Session = Depends(get_db)) -> dict:
    bid = load_bid(db, bid_id, caller)
    result = copilot.ask(db, bid, body.question)
    audit.record(db, caller.id, "copilot.asked", "Bid", bid.id,
                 {"question": body.question[:300], "citations": [c["chunkId"] for c in result["citations"]]})
    db.commit()
    return result


@router.get("/api/documents/{document_id}/download")
def download(document_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> Response:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found.")
    if doc.bid_id:
        load_bid(db, doc.bid_id, caller)
    elif doc.tender_id:
        load_tender(db, doc.tender_id, caller)
    audit.record(db, caller.id, "document.downloaded", "Document", doc.id, {})
    db.commit()
    return Response(storage.get(doc.storage_key), media_type=doc.content_type, headers={
        "Content-Disposition": f'inline; filename="{doc.file_name}"', "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store"})
