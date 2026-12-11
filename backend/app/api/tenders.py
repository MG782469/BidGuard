"""Tenders and their requirements. AI drafts requirements; only officer-approved ones become rules."""

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api import dto
from app.db import get_db
from app.domain.rules import validate_expression
from app.domain.states import InvalidTransition, RuleStatus, TenderStatus, check_tender_transition
from app.models import Bid, Organization, Rule, Tender, utcnow
from app.security.deps import Caller, any_user, officer_only
from app.security.ratelimit import limiter
from app.security.uploads import RejectedUpload
from app.services import audit, documents
from app.workers.celery_app import enqueue_tender

router = APIRouter(prefix="/api/tenders", tags=["tenders"])


def load_tender(db: Session, tender_id: str, caller: Caller) -> Tender:
    tender = db.get(Tender, tender_id)
    if tender is None or (not caller.is_officer and tender.status not in (TenderStatus.PUBLISHED,
                                                                          TenderStatus.CLOSED)):
        raise HTTPException(404, "Tender not found.")
    return tender


def _editable(tender: Tender) -> None:
    if tender.status in (TenderStatus.PUBLISHED, TenderStatus.CLOSED):
        raise HTTPException(409, "Requirements cannot change after the tender is published.")


@router.get("")
def list_tenders(status: str | None = None, search: str | None = None, page: int = 1, pageSize: int = 20,  # noqa: N803
                 caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> dict:
    page, size = max(page, 1), min(max(pageSize, 1), 100)
    q = select(Tender)
    if not caller.is_officer:
        q = q.where(Tender.status == TenderStatus.PUBLISHED)
    if status:
        q = q.where(Tender.status == status)
    if search:
        like = f"%{search.strip()[:100]}%"
        q = q.where(or_(Tender.title.ilike(like), Tender.gem_bid_number.ilike(like)))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    items = db.execute(q.order_by(Tender.created_at.desc()).offset((page - 1) * size).limit(size)).scalars()
    return dto.paged([dto.tender(t) for t in items], page, size, total)


@router.get("/{tender_id}")
def get_tender(tender_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> dict:
    return dto.tender(load_tender(db, tender_id, caller))


@router.post("")
def create_tender(body: dto.TenderBody, caller: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:
    if db.execute(select(Tender).where(Tender.gem_bid_number == body.gem_bid_number.strip())).scalar_one_or_none():
        raise HTTPException(409, "A tender with this bid number already exists.")
    tender = Tender(gem_bid_number=body.gem_bid_number.strip(), title=body.title.strip(), category=body.category,
                    estimated_value=body.estimated_value, emd_amount=body.emd_amount, bid_end_date=body.bid_end_date,
                    freshness_days=body.freshness_days, created_by=caller.id)
    db.add(tender)
    db.flush()
    audit.record(db, caller.id, "tender.created", "Tender", tender.id, {"gemBidNumber": tender.gem_bid_number})
    db.commit()
    return dto.tender(tender)


@router.post("/{tender_id}/document", dependencies=[Depends(limiter("upload"))])
async def upload_tender_document(tender_id: str, background: BackgroundTasks, file: UploadFile = File(...),
                                 caller: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    try:
        check_tender_transition(tender.status, TenderStatus.EXTRACTING)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    data = await file.read()
    try:
        doc = documents.store(db, file_name=file.filename or "tender.pdf", data=data, uploaded_by=caller.id,
                              tender_id=tender.id)
    except RejectedUpload as exc:
        audit.record(db, caller.id, "upload.rejected", "Tender", tender.id, {"reason": str(exc)})
        db.commit()
        raise HTTPException(422, str(exc)) from exc
    tender.tender_document_id = doc.id
    tender.status = TenderStatus.EXTRACTING
    tender.failure_reason = None
    audit.record(db, caller.id, "tender.document_uploaded", "Tender", tender.id, {"sha256": doc.sha256})
    db.commit()
    background.add_task(enqueue_tender, tender.id)
    return dto.tender(tender)


@router.post("/{tender_id}/publish")
def publish(tender_id: str, caller: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:
    tender = load_tender(db, tender_id, caller)
    rules = list(db.execute(select(Rule).where(Rule.tender_id == tender.id)).scalars())
    if not rules or any(r.status != RuleStatus.APPROVED for r in rules):
        raise HTTPException(409, "Approve or delete every draft requirement before publishing.")
    try:
        check_tender_transition(tender.status, TenderStatus.PUBLISHED)
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    tender.status, tender.published_at = TenderStatus.PUBLISHED, utcnow()
    audit.record(db, caller.id, "tender.published", "Tender", tender.id,
                 {"rules": {r.code: r.expression for r in rules}})
    db.commit()
    return dto.tender(tender)


# ------------------------------------------------------------------ requirements


@router.get("/{tender_id}/rules")
def list_rules(tender_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> list[dict]:
    tender = load_tender(db, tender_id, caller)
    q = select(Rule).where(Rule.tender_id == tender.id).order_by(Rule.code)
    if not caller.is_officer:
        q = q.where(Rule.status == RuleStatus.APPROVED)
    return [dto.rule(r) for r in db.execute(q).scalars()]


def _apply(rule: Rule, body: dto.RuleBody) -> None:
    if problems := validate_expression(body.expression):
        raise HTTPException(422, f"Invalid rule expression: {problems[0]}")
    rule.code, rule.title, rule.category = body.code.upper(), body.title.strip(), body.category
    rule.is_mandatory, rule.weight, rule.expression, rule.as_of = (body.is_mandatory, body.weight, body.expression,
                                                                   body.as_of or "$bidEndDate")
    rule.source_clause, rule.source_page, rule.exemption_kind = body.source_clause, body.source_page, body.exemption_kind


@router.post("/{tender_id}/rules")
def create_rule(tender_id: str, body: dto.RuleBody, caller: Caller = Depends(officer_only),
                db: Session = Depends(get_db)) -> dict:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    if db.execute(select(Rule).where(Rule.tender_id == tender.id, Rule.code == body.code.upper())).first():
        raise HTTPException(409, "A requirement with this code already exists.")
    rule = Rule(tender_id=tender.id, status=RuleStatus.AI_DRAFT, drafted_by="officer")
    _apply(rule, body)
    db.add(rule)
    db.flush()
    audit.record(db, caller.id, "rule.created", "Rule", rule.id, {"code": rule.code, "expression": rule.expression})
    db.commit()
    return dto.rule(rule)


def _load_rule(db: Session, tender: Tender, rule_id: str) -> Rule:
    rule = db.get(Rule, rule_id)
    if rule is None or rule.tender_id != tender.id:
        raise HTTPException(404, "Requirement not found.")
    return rule


@router.put("/{tender_id}/rules/{rule_id}")
def update_rule(tender_id: str, rule_id: str, body: dto.RuleBody, caller: Caller = Depends(officer_only),
                db: Session = Depends(get_db)) -> dict:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    rule = _load_rule(db, tender, rule_id)
    before = dto.rule(rule)
    _apply(rule, body)
    rule.status, rule.approved_by, rule.approved_at = RuleStatus.AI_DRAFT, None, None  # an edit needs re-approval
    rule.drafted_by = "officer"
    audit.record(db, caller.id, "rule.updated", "Rule", rule.id, {"before": before["expression"],
                                                                 "after": rule.expression})
    db.commit()
    return dto.rule(rule)


@router.delete("/{tender_id}/rules/{rule_id}", status_code=204)
def delete_rule(tender_id: str, rule_id: str, caller: Caller = Depends(officer_only),
                db: Session = Depends(get_db)) -> None:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    rule = _load_rule(db, tender, rule_id)
    audit.record(db, caller.id, "rule.deleted", "Rule", rule.id, {"code": rule.code})
    db.delete(rule)
    db.commit()


def _approve(db: Session, caller: Caller, rules: list[Rule]) -> None:
    for rule in rules:
        if rule.status != RuleStatus.APPROVED:
            rule.status, rule.approved_by, rule.approved_at = RuleStatus.APPROVED, caller.id, utcnow()
            audit.record(db, caller.id, "rule.approved", "Rule", rule.id,
                         {"code": rule.code, "draftedBy": rule.drafted_by, "expression": rule.expression})


@router.post("/{tender_id}/rules/{rule_id}/approve")
def approve_rule(tender_id: str, rule_id: str, caller: Caller = Depends(officer_only),
                 db: Session = Depends(get_db)) -> list[dict]:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    _approve(db, caller, [_load_rule(db, tender, rule_id)])
    db.commit()
    return list_rules(tender_id, caller, db)


@router.post("/{tender_id}/rules/approve-all")
def approve_all(tender_id: str, caller: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> list[dict]:
    tender = load_tender(db, tender_id, caller)
    _editable(tender)
    _approve(db, caller, list(db.execute(select(Rule).where(Rule.tender_id == tender.id)).scalars()))
    db.commit()
    return list_rules(tender_id, caller, db)


@router.get("/{tender_id}/bids")
def tender_bids(tender_id: str, caller: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> list[dict]:
    tender = load_tender(db, tender_id, caller)
    rows = db.execute(select(Bid, Organization).join(Organization, Organization.id == Bid.org_id)
                      .where(Bid.tender_id == tender.id, Bid.is_simulation.is_(False))
                      .order_by(Bid.created_at)).all()
    return [dto.bid(b, tender, o) for b, o in rows]
