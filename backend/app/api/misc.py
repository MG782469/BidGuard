"""Organisation profile, notifications, dashboard, audit log, and demo controls for source outages."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters import sources as src
from app.api import dto
from app.db import get_db
from app.models import (AuditEvent, Bid, Credential, Document, Notification, Organization, RequirementResult, Rule,
                        Tender)
from app.security.deps import Caller, admin_only, any_user, bidder_only, officer_only
from app.services import audit

router = APIRouter(tags=["misc"])


# ------------------------------------------------------------------ organisation


def _my_org(db: Session, caller: Caller) -> Organization:
    org = db.get(Organization, caller.org_id) if caller.org_id else None
    if org is None:
        raise HTTPException(404, "No organisation.")
    return org


@router.get("/api/organizations/me")
def my_org(caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> dict:
    return dto.organization(_my_org(db, caller))


@router.put("/api/organizations/me")
def update_org(body: dto.OrganizationBody, caller: Caller = Depends(bidder_only), db: Session = Depends(get_db)) -> dict:
    org = _my_org(db, caller)
    before = dto.organization(org)
    for attr in ("legal_name", "gstin", "udyam_number", "cin", "epfo_code", "category", "is_startup", "dpiit_number"):
        setattr(org, attr, getattr(body, attr))
    after = dto.organization(org)
    audit.record(db, caller.id, "organization.updated", "Organization", org.id,
                 {k: after[k] for k in after if k != "credentials" and before.get(k) != after[k]})
    db.commit()
    return after


@router.post("/api/organizations/me/credentials")
def add_credential(body: dto.CredentialBody, caller: Caller = Depends(bidder_only),
                   db: Session = Depends(get_db)) -> dict:
    org = _my_org(db, caller)
    if body.issued_on and body.expires_on and body.expires_on <= body.issued_on:
        raise HTTPException(422, "Expiry must be after the issue date.")
    cred = Credential(org_id=org.id, type=body.type, number=body.number.strip(), issued_on=body.issued_on,
                      expires_on=body.expires_on)
    db.add(cred)
    db.flush()
    audit.record(db, caller.id, "credential.added", "Organization", org.id, {"type": cred.type})
    db.commit()
    return dto.credential(cred)


# ------------------------------------------------------------------ notifications


@router.get("/api/notifications")
def notifications(unreadOnly: bool = False, caller: Caller = Depends(any_user),  # noqa: N803
                  db: Session = Depends(get_db)) -> list[dict]:
    q = select(Notification).where(Notification.user_id == caller.id)
    if unreadOnly:
        q = q.where(Notification.is_read.is_(False))
    return [dto.notification(n) for n in db.execute(q.order_by(Notification.created_at.desc()).limit(100)).scalars()]


@router.post("/api/notifications/{notification_id}/read", status_code=204)
def mark_read(notification_id: str, caller: Caller = Depends(any_user), db: Session = Depends(get_db)) -> None:
    n = db.get(Notification, notification_id)
    if n is None or n.user_id != caller.id:
        raise HTTPException(404, "Notification not found.")
    n.is_read = True
    db.commit()


# ------------------------------------------------------------------ dashboard


@router.get("/api/dashboard/stats")
def stats(_: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:
    official = Bid.is_simulation.is_(False)
    by_decision = dict(db.execute(select(func.coalesce(Bid.decision, Bid.suggested_decision, Bid.status),
                                         func.count()).where(official).group_by(
        func.coalesce(Bid.decision, Bid.suggested_decision, Bid.status))).all())
    by_state = dict(db.execute(select(func.coalesce(RequirementResult.override_state, RequirementResult.state),
                                      func.count()).join(Bid, Bid.id == RequirementResult.bid_id).where(official)
                               .group_by(func.coalesce(RequirementResult.override_state,
                                                       RequirementResult.state))).all())
    failing = db.execute(
        select(Rule.code, Rule.title, func.count()).join(RequirementResult, RequirementResult.rule_id == Rule.id)
        .join(Bid, Bid.id == RequirementResult.bid_id)
        .where(official, func.coalesce(RequirementResult.override_state, RequirementResult.state) != "VERIFIED")
        .group_by(Rule.code, Rule.title).order_by(func.count().desc()).limit(5)).all()
    return {
        "totalTenders": db.execute(select(func.count()).select_from(Tender)).scalar_one(),
        "publishedTenders": db.execute(select(func.count()).select_from(Tender)
                                       .where(Tender.status == "Published")).scalar_one(),
        "totalBids": db.execute(select(func.count()).select_from(Bid).where(official)).scalar_one(),
        "bidsByDecision": by_decision, "requirementsByState": by_state,
        "topFailingRules": [{"ruleCode": c, "ruleTitle": t, "failures": n} for c, t, n in failing],
        "sourceOutages": src.outages(),
        "circuitBreakers": {name: b.state for name, b in src.BREAKERS.items()},
    }


# ------------------------------------------------------------------ audit


@router.get("/api/audit")
def audit_log(entityType: str | None = None, entityId: str | None = None, page: int = 1,  # noqa: N803
              pageSize: int = 50, _: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:  # noqa: N803
    page, size = max(page, 1), min(max(pageSize, 1), 200)
    # Bidder pre-flights are private: their events stay in the chain (verification covers them) but are not listed.
    simulations = select(Bid.id).where(Bid.is_simulation.is_(True))
    q = select(AuditEvent).where(
        ~((AuditEvent.entity_type == "Bid") & AuditEvent.entity_id.in_(simulations)),
        ~((AuditEvent.entity_type == "Document")
          & AuditEvent.entity_id.in_(select(Document.id).where(Document.bid_id.in_(simulations)))))
    if entityType:
        q = q.where(AuditEvent.entity_type == entityType)
    if entityId:
        q = q.where(AuditEvent.entity_id == entityId)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    items = db.execute(q.order_by(AuditEvent.sequence.desc()).offset((page - 1) * size).limit(size)).scalars()
    return dto.paged([dto.audit_event(e) for e in items], page, size, total)


@router.get("/api/audit/verify")
def audit_verify(_: Caller = Depends(officer_only), db: Session = Depends(get_db)) -> dict:
    return audit.verify(db)


# ------------------------------------------------------------------ demo: source outages


@router.get("/api/admin/sources")
def source_status(_: Caller = Depends(officer_only)) -> dict:
    return {"outages": src.outages(), "breakers": {n: b.state for n, b in src.BREAKERS.items()},
            "mocked": True}


@router.post("/api/admin/sources/{name}/outage")
def toggle_outage(name: str, down: bool = True, caller: Caller = Depends(admin_only),
                  db: Session = Depends(get_db)) -> dict:
    if name.upper() not in src.BREAKERS:
        raise HTTPException(404, "Unknown source.")
    src.set_outage(name, down)
    audit.record(db, caller.id, "source.outage_simulated" if down else "source.outage_cleared", "Source",
                 name.upper(), {})
    db.commit()
    return source_status(caller)
