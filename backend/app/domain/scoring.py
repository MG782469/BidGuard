"""Exemptions, scoring, suggested decision, risk and the bidder's fix list. All deterministic."""

from dataclasses import dataclass

from app.domain.states import BidDecision, ExemptionKind, OrgCategory, RequirementState as S


def exemption(kind: str | None, category: str, is_startup: bool, udyam_active: bool,
              udyam_number: str | None, dpiit_number: str | None) -> str | None:
    """Statutory relaxations: EMD for MSEs with an active Udyam registration and for DPIIT startups (GFR 2017 r.170);
    prior experience/turnover for DPIIT-recognised startups."""
    if kind == ExemptionKind.EMD:
        if category == OrgCategory.MSE and udyam_active:
            return f"EMD exempted: MSE with Udyam registration {udyam_number} active on the due date"
        if is_startup:
            return f"EMD exempted: DPIIT-recognised startup {dpiit_number}"
    if kind == ExemptionKind.PRIOR_EXPERIENCE_TURNOVER and is_startup:
        return f"Prior experience/turnover relaxed: DPIIT-recognised startup {dpiit_number}"
    return None


@dataclass(frozen=True)
class Item:
    code: str
    title: str
    mandatory: bool
    weight: float
    state: str
    tier: str | None
    explanation: str


def score(items: list[Item]) -> float:
    total = sum(i.weight for i in items)
    if total == 0:
        return 100.0
    return round(sum(i.weight for i in items if i.state == S.VERIFIED) / total * 100, 2)


def suggested_decision(items: list[Item]) -> str:
    mandatory = [i for i in items if i.mandatory]
    if any(i.state == S.NON_COMPLIANT for i in mandatory):
        return BidDecision.NON_COMPLIANT
    if any(i.state in (S.DISCREPANCY, S.MANUAL_REVIEW, S.PENDING) for i in mandatory):
        return BidDecision.NEEDS_CLARIFICATION
    return BidDecision.COMPLIANT


def risk(items: list[Item]) -> tuple[str, list[str]]:
    reasons: list[str] = []
    for i in items:
        if i.state == S.DISCREPANCY:
            reasons.append(f"{i.code}: evidence conflicts with an authorised source")
        elif i.state == S.NON_COMPLIANT and i.mandatory:
            reasons.append(f"{i.code}: mandatory requirement not met")
    high = bool(reasons)
    for i in items:
        if i.state == S.MANUAL_REVIEW:
            reasons.append(f"{i.code}: needs manual review")
        elif i.state == S.VERIFIED and i.mandatory and i.tier in ("T3", "T4"):
            reasons.append(f"{i.code}: verified on {i.tier} evidence only (no authorised source)")
    if high:
        return "High", reasons
    return ("Medium", reasons) if reasons else ("Low", reasons)


def fix_list(items: list[Item]) -> list[dict]:
    """For the bidder pre-flight: what to fix first (mandatory gaps, then by score points recovered)."""
    total = sum(i.weight for i in items) or 1
    fixes = []
    for i in items:
        if i.state == S.VERIFIED:
            continue
        if i.state == S.DISCREPANCY:
            action = f"Your document conflicts with the official record for \"{i.title}\". Check the identifier and name."
        elif i.state == S.MANUAL_REVIEW:
            action = f"Upload a clearer or official document that shows: {i.title}."
        else:
            action = f"Meet the requirement \"{i.title}\" ({i.explanation})."
        fixes.append({"ruleCode": i.code, "ruleTitle": i.title, "isMandatory": i.mandatory, "currentState": i.state,
                      "scoreGain": round(i.weight / total * 100, 2), "action": action})
    return sorted(fixes, key=lambda f: (not f["isMandatory"], -f["scoreGain"]))
