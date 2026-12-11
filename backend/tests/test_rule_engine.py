from datetime import date

from app.domain.rules import (Fact, FactSet, Policy, SourceFact, evaluate, parse_date, to_state,
                              validate_expression)
from app.domain.states import RequirementState as S
from app.domain.states import SourceCheckStatus as C

DUE = date(2026, 12, 15)
GST_RULE = {"all": [{"field": "gstin", "op": "exists"}, {"field": "gstin", "op": "verified", "source": "GST"}]}


def facts(values=None, sources=None) -> FactSet:
    return FactSet(values or {}, sources or {}, {"bidEndDate": DUE.isoformat()})


def gst(status=C.MATCH, history=None) -> dict:
    return {"GST": SourceFact(status, "29AABCN5678P1ZJ", "Navachar Technologies Pvt Ltd",
                              history or [{"status": "Active", "from": "2020-07-01"}])}


def state(expr, fs, as_of=DUE, policy=Policy()) -> str:
    return to_state(evaluate(expr, fs, as_of, policy))


def test_grammar_validation():
    assert validate_expression(GST_RULE) == []
    assert validate_expression({"field": "x", "op": "~="})[0].startswith("Unknown operator")
    assert validate_expression({"field": "x", "op": ">="}) == ["Operator '>=' requires a 'value'."]
    assert validate_expression({"field": "gstin", "op": "verified"})  # missing source
    assert validate_expression({"all": []}) == ["'all' requires a non-empty array."]


def test_match_is_not_compliance_when_cancelled_before_due_date():
    """The deck's headline case: GSTIN and name match, but the registration was cancelled two weeks earlier."""
    history = [{"status": "Active", "from": "2020-07-01"}, {"status": "Cancelled", "from": "2026-12-01"}]
    fs = facts({"gstin": Fact("29AABCN5678P1ZJ", 0.95)}, gst(history=history))
    result = evaluate(GST_RULE, fs, DUE)
    assert to_state(result) == S.NON_COMPLIANT
    assert "Cancelled" in result.explanation


def test_point_in_time_suspension_after_due_date_still_verified():
    history = [{"status": "Active", "from": "2020-02-10"}, {"status": "Suspended", "from": "2027-01-10"}]
    fs = facts({"gstin": Fact("24AAKCV4321M1Z4", 0.95)}, gst(history=history))
    assert state(GST_RULE, fs) == S.VERIFIED
    assert state(GST_RULE, fs, as_of=date(2027, 2, 1)) == S.NON_COMPLIANT


def test_conflict_or_not_found_at_source_is_discrepancy():
    fs = facts({"gstin": Fact("29AABCN5678P1ZJ", 0.95)}, gst(status=C.CONFLICT))
    assert state(GST_RULE, fs) == S.DISCREPANCY
    fs = facts({"gstin": Fact("29AABCN5678P1ZJ", 0.95)}, gst(status=C.NOT_FOUND))
    assert state(GST_RULE, fs) == S.DISCREPANCY


def test_source_down_or_ambiguous_name_goes_to_manual_review_never_pass():
    for status in (C.UNAVAILABLE, C.NAME_AMBIGUOUS):
        fs = facts({"gstin": Fact("29AABCN5678P1ZJ", 0.95)}, gst(status=status))
        assert state(GST_RULE, fs) == S.MANUAL_REVIEW


def test_low_ocr_confidence_goes_to_manual_review():
    rule = {"field": "turnover.avg3y", "op": ">=", "value": 5_000_000}
    assert state(rule, facts({"turnover.avg3y": Fact("6000000", 0.95)})) == S.VERIFIED
    assert state(rule, facts({"turnover.avg3y": Fact("6000000", 0.4)})) == S.MANUAL_REVIEW
    assert state(rule, facts({"turnover.avg3y": Fact("4000000", 0.4)})) == S.MANUAL_REVIEW
    assert state(rule, facts({"turnover.avg3y": Fact("4000000", 0.95)})) == S.NON_COMPLIANT


def test_missing_evidence_is_manual_review():
    assert state({"field": "oem.authorization", "op": "exists"}, facts()) == S.MANUAL_REVIEW


def test_clean_failure_decides_even_if_a_sibling_is_shaky():
    rule = {"all": [{"field": "experience.years", "op": ">=", "value": 3},
                    {"field": "turnover.avg3y", "op": ">=", "value": 5_000_000}]}
    fs = facts({"experience.years": Fact("2", 0.95), "turnover.avg3y": Fact("6000000", 0.3)})
    assert state(rule, fs) == S.NON_COMPLIANT


def test_any_with_one_clean_pass_is_verified():
    rule = {"any": [{"field": "a", "op": "exists"}, {"field": "b", "op": "exists"}]}
    assert state(rule, facts({"a": Fact("x", 0.95)})) == S.VERIFIED


def test_date_comparison_uses_tender_variable():
    rule = {"field": "iso9001.expiry", "op": "after", "value": "$bidEndDate"}
    assert state(rule, facts({"iso9001.expiry": Fact("2027-12-31", 0.9)})) == S.VERIFIED
    assert state(rule, facts({"iso9001.expiry": Fact("2025-06-30", 0.9)})) == S.NON_COMPLIANT


def test_injection_flag_forces_manual_review():
    fs = facts({"oem.authorization": Fact("yes", 0.9, flags={"injection_suspected"})})
    assert state({"field": "oem.authorization", "op": "exists"}, fs) == S.MANUAL_REVIEW


def test_parse_date_formats():
    assert parse_date("31/12/2027") == date(2027, 12, 31)
    assert parse_date("2027-12-31") == date(2027, 12, 31)
    assert parse_date("December 31, 2027") == date(2027, 12, 31)
    assert parse_date("not a date") is None


def test_gstin_check_digit_matches_gstn_algorithm():
    from app.domain.matching import gstin_check_digit, gstin_problem, pan_problem

    assert gstin_check_digit("27AAPFU0939F1Z") == "V"  # a published, genuine GSTIN
    for demo in ("27AAECS1234K1ZD", "29AABCN5678P1ZJ", "24AAKCV4321M1Z4"):
        assert gstin_problem(demo) is None
    assert "Check digit" in gstin_problem("27AAECS1234K1Z5")  # one character altered
    assert "State code" in gstin_problem("99AAECS1234K1ZD")
    assert pan_problem("AAECS1234K") is None and "holder type" in pan_problem("ABCDE1234F")
