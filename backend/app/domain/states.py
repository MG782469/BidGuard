"""Enumerations and the state machines that guard every status change."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "Admin"
    OFFICER = "Officer"
    BIDDER = "Bidder"


class OrgCategory(StrEnum):
    MSE = "MSE"
    MEDIUM = "Medium"
    LARGE = "Large"


class TenderStatus(StrEnum):
    DRAFT = "Draft"
    EXTRACTING = "Extracting"
    RULES_EXTRACTED = "RulesExtracted"
    PUBLISHED = "Published"
    CLOSED = "Closed"


class RuleStatus(StrEnum):
    AI_DRAFT = "AiDraft"
    APPROVED = "Approved"


class RuleCategory(StrEnum):
    ELIGIBILITY = "Eligibility"
    TECHNICAL = "Technical"
    FINANCIAL = "Financial"
    DOCUMENT = "Document"


class ExemptionKind(StrEnum):
    EMD = "Emd"
    PRIOR_EXPERIENCE_TURNOVER = "PriorExperienceTurnover"


class BidStatus(StrEnum):
    UPLOADED = "Uploaded"
    EXTRACTING = "Extracting"
    VERIFYING = "Verifying"
    EVALUATING = "Evaluating"
    UNDER_REVIEW = "UnderReview"
    DECIDED = "Decided"
    FAILED = "Failed"


class BidDecision(StrEnum):
    COMPLIANT = "Compliant"
    NON_COMPLIANT = "NonCompliant"
    NEEDS_CLARIFICATION = "NeedsClarification"


class RequirementState(StrEnum):
    """The five explicit per-requirement outcomes."""

    VERIFIED = "VERIFIED"
    NON_COMPLIANT = "NON_COMPLIANT"
    DISCREPANCY = "DISCREPANCY"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    PENDING = "PENDING"


class Tier(StrEnum):
    """Evidence provenance. Shows how strong a piece of evidence is; never decides compliance."""

    T1 = "T1"  # authorised source (registry adapter)
    T2 = "T2"  # digitally signed document
    T3 = "T3"  # document text or OCR scan, unsigned
    T4 = "T4"  # self-declaration (profile entry or declaration form)


TIER_STRENGTH = {Tier.T1: 4, Tier.T2: 3, Tier.T3: 2, Tier.T4: 1}


class SourceName(StrEnum):
    GST = "GST"
    MCA = "MCA"
    UDYAM = "Udyam"
    EPFO = "EPFO"
    DIGILOCKER = "DigiLocker"


class SourceCheckStatus(StrEnum):
    MATCH = "Match"  # identifier found and the legal name matches
    NAME_AMBIGUOUS = "NameAmbiguous"  # found, but the name is neither a clear match nor a clear conflict
    CONFLICT = "Conflict"  # found, but the record contradicts the document (different holder)
    NOT_FOUND = "NotFound"
    UNAVAILABLE = "Unavailable"  # source down / circuit open and no fresh cache


class InvalidTransition(Exception):
    pass


_TENDER_FLOW = {
    TenderStatus.DRAFT: {TenderStatus.EXTRACTING},
    TenderStatus.EXTRACTING: {TenderStatus.RULES_EXTRACTED, TenderStatus.DRAFT},
    TenderStatus.RULES_EXTRACTED: {TenderStatus.EXTRACTING, TenderStatus.PUBLISHED},
    TenderStatus.PUBLISHED: {TenderStatus.CLOSED},
    TenderStatus.CLOSED: set(),
}

_BID_FLOW = {
    BidStatus.UPLOADED: {BidStatus.EXTRACTING},
    BidStatus.EXTRACTING: {BidStatus.VERIFYING, BidStatus.FAILED},
    BidStatus.VERIFYING: {BidStatus.EVALUATING, BidStatus.FAILED},
    BidStatus.EVALUATING: {BidStatus.UNDER_REVIEW, BidStatus.FAILED},
    BidStatus.UNDER_REVIEW: {BidStatus.DECIDED, BidStatus.EXTRACTING},
    BidStatus.DECIDED: set(),
    BidStatus.FAILED: {BidStatus.EXTRACTING},
}


def check_tender_transition(current: str, target: str) -> None:
    if TenderStatus(target) not in _TENDER_FLOW[TenderStatus(current)]:
        raise InvalidTransition(f"Tender cannot move from {current} to {target}.")


def check_bid_transition(current: str, target: str) -> None:
    if BidStatus(target) not in _BID_FLOW[BidStatus(current)]:
        raise InvalidTransition(f"Bid cannot move from {current} to {target}.")


def check_requirement_transition(current: str, target: str, *, via_rule_engine: bool) -> None:
    """PENDING can only leave through the rule engine: nothing jumps straight to VERIFIED."""
    if current == RequirementState.PENDING and not via_rule_engine:
        raise InvalidTransition("A PENDING requirement can only be resolved by the rule engine.")
