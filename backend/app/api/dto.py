"""Response shapes (camelCase JSON, enums as strings) and request bodies."""

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.models import (AuditEvent, Bid, Credential, Document, Notification, Organization, RequirementResult, Rule,
                        SourceCheck, Tender, User)


class Body(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


def iso(v) -> str | None:
    return v.isoformat() if v is not None else None


def user(u: User) -> dict[str, Any]:
    return {"id": u.id, "email": u.email, "fullName": u.full_name, "role": u.role, "organizationId": u.org_id,
            "isActive": u.is_active}


def tender(t: Tender) -> dict[str, Any]:
    return {"id": t.id, "gemBidNumber": t.gem_bid_number, "title": t.title, "category": t.category,
            "estimatedValue": t.estimated_value, "emdAmount": t.emd_amount, "bidEndDate": iso(t.bid_end_date),
            "freshnessDays": t.freshness_days, "status": t.status, "tenderDocumentId": t.tender_document_id,
            "extractionEngine": t.extraction_engine, "failureReason": t.failure_reason,
            "publishedAt": iso(t.published_at), "createdAt": iso(t.created_at)}


def rule(r: Rule) -> dict[str, Any]:
    return {"id": r.id, "tenderId": r.tender_id, "code": r.code, "title": r.title, "category": r.category,
            "isMandatory": r.is_mandatory, "weight": r.weight, "expression": r.expression, "asOf": r.as_of,
            "sourceClause": r.source_clause, "sourcePage": r.source_page, "exemptionKind": r.exemption_kind,
            "status": r.status, "draftedBy": r.drafted_by, "approvedAt": iso(r.approved_at)}


def bid(b: Bid, t: Tender | None = None, org: Organization | None = None) -> dict[str, Any]:
    return {"id": b.id, "tenderId": b.tender_id, "tenderTitle": t.title if t else None,
            "gemBidNumber": t.gem_bid_number if t else None, "organizationId": b.org_id,
            "organizationName": org.legal_name if org else None, "isSimulation": b.is_simulation,
            "status": b.status, "submittedAt": iso(b.submitted_at), "overallScore": b.overall_score,
            "suggestedDecision": b.suggested_decision, "riskLevel": b.risk_level, "riskReasons": b.risk_reasons or [],
            "decision": b.decision, "decisionRemarks": b.decision_remarks, "failureReason": b.failure_reason,
            "processingMs": b.processing_ms, "createdAt": iso(b.created_at)}


def document(d: Document) -> dict[str, Any]:
    return {"id": d.id, "fileName": d.file_name, "contentType": d.content_type, "sizeBytes": d.size_bytes,
            "sha256": d.sha256, "docType": d.doc_type, "extractionStatus": d.extraction_status,
            "ocrUsed": d.ocr_used, "signed": d.signed, "injectionFlags": d.injection_flags or [],
            "createdAt": iso(d.created_at)}


def source_check(c: SourceCheck) -> dict[str, Any]:
    return {"source": c.source, "identifier": c.identifier, "status": c.status, "registeredName": c.registered_name,
            "nameScore": c.name_score, "statusOnDate": c.status_as_of, "asOfDate": iso(c.as_of_date),
            "history": (c.record or {}).get("history", []), "fromCache": c.from_cache, "checkedAt": iso(c.checked_at)}


def requirement(r: RequirementResult, rl: Rule) -> dict[str, Any]:
    return {"id": r.id, "ruleId": rl.id, "ruleCode": rl.code, "ruleTitle": rl.title, "category": rl.category,
            "isMandatory": rl.is_mandatory, "weight": rl.weight, "state": r.state, "effectiveState": r.effective_state,
            "tier": r.tier, "flags": r.flags or [], "exempted": r.exempted, "asOfDate": iso(r.as_of_date),
            "explanation": r.explanation, "evidence": r.evidence or [], "officerOverride": r.override_state,
            "overrideReason": r.override_reason, "sourceClause": rl.source_clause, "sourcePage": rl.source_page}


def credential(c: Credential) -> dict[str, Any]:
    return {"id": c.id, "type": c.type, "number": c.number, "issuedOn": iso(c.issued_on),
            "expiresOn": iso(c.expires_on)}


def organization(o: Organization) -> dict[str, Any]:
    return {"id": o.id, "legalName": o.legal_name, "pan": f"XXXXXX{o.pan_last4}", "gstin": o.gstin, "udyamNumber": o.udyam_number, "cin": o.cin,
            "epfoCode": o.epfo_code, "category": o.category, "isStartup": o.is_startup,
            "dpiitNumber": o.dpiit_number, "credentials": [credential(c) for c in o.credentials]}


def notification(n: Notification) -> dict[str, Any]:
    return {"id": n.id, "type": n.type, "message": n.message, "referenceId": n.reference_id, "isRead": n.is_read,
            "createdAt": iso(n.created_at)}


def audit_event(e: AuditEvent) -> dict[str, Any]:
    return {"id": e.id, "sequence": e.sequence, "timestamp": iso(e.timestamp), "actorId": e.actor_id,
            "action": e.action, "entityType": e.entity_type, "entityId": e.entity_id, "payloadJson": e.payload_json,
            "hash": e.hash, "prevHash": e.prev_hash}


def paged(items: list, page: int, page_size: int, total: int) -> dict[str, Any]:
    return {"items": items, "page": page, "pageSize": page_size, "total": total}


# ------------------------------------------------------------------ requests

Category = Literal["MSE", "Medium", "Large"]
RoleName = Literal["Admin", "Officer", "Bidder"]
RuleCategoryName = Literal["Eligibility", "Technical", "Financial", "Document"]
ExemptionName = Literal["Emd", "PriorExperienceTurnover"]
StateName = Literal["VERIFIED", "NON_COMPLIANT", "DISCREPANCY", "MANUAL_REVIEW"]
DecisionName = Literal["Compliant", "NonCompliant", "NeedsClarification"]


class LoginBody(Body):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class RefreshBody(Body):
    refresh_token: str = Field(max_length=200)


class RegisterBody(Body):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=2, max_length=200)
    organization_name: str = Field(min_length=2, max_length=300)
    pan: str = Field(pattern=r"^[A-Za-z]{5}\d{4}[A-Za-z]$")
    category: Category

    @field_validator("pan")
    @classmethod
    def _real_pan(cls, v: str) -> str:
        from app.domain.matching import pan_problem
        if problem := pan_problem(v):
            raise ValueError(problem)
        return v.upper()


class CreateUserBody(Body):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=2, max_length=200)
    role: RoleName


class TenderBody(Body):
    gem_bid_number: str = Field(min_length=3, max_length=60)
    title: str = Field(min_length=3, max_length=300)
    category: str = Field(min_length=2, max_length=100)
    estimated_value: float = Field(gt=0)
    emd_amount: float = Field(ge=0)
    bid_end_date: date
    freshness_days: int = Field(default=7, ge=0, le=365)


class RuleBody(Body):
    tender_id: str | None = None
    rule_id: str | None = None
    code: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9\-_.]+$")
    title: str = Field(min_length=3, max_length=300)
    category: RuleCategoryName
    is_mandatory: bool = True
    weight: float = Field(default=1, ge=0, le=100)
    expression: dict[str, Any]
    as_of: str = Field(default="$bidEndDate", max_length=40)
    source_clause: str | None = Field(default=None, max_length=2000)
    source_page: int | None = Field(default=None, ge=1)
    exemption_kind: ExemptionName | None = None


class OverrideBody(Body):
    state: StateName
    reason: str = Field(min_length=5, max_length=2000)


class DecisionBody(Body):
    decision: DecisionName
    remarks: str = Field(min_length=5, max_length=4000)


class OrganizationBody(Body):
    legal_name: str = Field(min_length=2, max_length=300)
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    udyam_number: str | None = Field(default=None, pattern=r"^UDYAM-[A-Z]{2}-\d{2}-\d{7}$")
    cin: str | None = Field(default=None, pattern=r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")
    epfo_code: str | None = Field(default=None, pattern=r"^[A-Z]{5}\d{7,10}$")
    category: Category
    is_startup: bool = False
    dpiit_number: str | None = Field(default=None, max_length=30)

    @field_validator("gstin", "udyam_number", "cin", "epfo_code", "dpiit_number", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return v.strip().upper() or None if isinstance(v, str) else v

    @field_validator("gstin")
    @classmethod
    def _real_gstin(cls, v: str | None) -> str | None:
        from app.domain.matching import gstin_problem
        if v and (problem := gstin_problem(v)):
            raise ValueError(problem)
        return v


class CredentialBody(Body):
    type: Literal["GST", "Udyam", "PAN", "EPFO", "ISO9001", "OemAuthorization", "ExperienceCertificate", "DPIIT",
                  "Other"]
    number: str = Field(min_length=2, max_length=80)
    issued_on: date | None = None
    expires_on: date | None = None


class CopilotBody(Body):
    question: str = Field(min_length=3, max_length=1000)
