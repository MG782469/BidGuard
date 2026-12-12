"""End-to-end through the API: tender -> AI-drafted requirements -> officer approval -> bids -> verdicts -> decision."""

from tests.conftest import (NAVACHAR_CANCELLED_GST, SHAKTI_COMPLIANT, demo_tender_id, make_pdf, states, submit_bid)

TENDER_PAGES = [
    """GeM Bid Document - Supply of 50 Servers
Eligibility Criteria:
1. Minimum Average Annual Turnover of the bidder during the last three years should be Rs. 50 Lakh.
2. The bidder must have at least 3 years of experience in supply of similar goods.
3. The bidder must hold an active GST registration (GSTIN) on the bid due date.""",
    """4. The bidder shall possess a valid ISO 9001 certificate.
5. Earnest Money Deposit (EMD) of Rs 1,00,000 is required. MSEs registered under Udyam are exempted.""",
]


def test_officer_tender_lifecycle(client, officer):
    t = client.post("/api/tenders", headers=officer, json={
        "gemBidNumber": "GEM/2026/B/2002", "title": "Supply of 50 Servers", "category": "IT Hardware",
        "estimatedValue": 9000000, "emdAmount": 100000, "bidEndDate": "2026-12-20"}).json()
    r = client.post(f"/api/tenders/{t['id']}/document", headers=officer,
                    files={"file": ("tender.pdf", make_pdf(TENDER_PAGES), "application/pdf")})
    assert r.status_code == 200, r.text
    t = client.get(f"/api/tenders/{t['id']}", headers=officer).json()
    assert t["status"] == "RulesExtracted"
    rules = client.get(f"/api/tenders/{t['id']}/rules", headers=officer).json()
    codes = {r["code"] for r in rules}
    assert {"FIN-TURNOVER", "ELG-EXPERIENCE", "ELG-GST", "TECH-ISO9001", "FIN-EMD"} <= codes
    assert all(r["status"] == "AiDraft" and r["sourcePage"] for r in rules)

    # Publishing is blocked until an officer approves every AI draft.
    assert client.post(f"/api/tenders/{t['id']}/publish", headers=officer).status_code == 409
    client.post(f"/api/tenders/{t['id']}/rules/approve-all", headers=officer)
    assert client.post(f"/api/tenders/{t['id']}/publish", headers=officer).json()["status"] == "Published"

    # Requirements are frozen once published.
    rid = rules[0]["id"]
    assert client.delete(f"/api/tenders/{t['id']}/rules/{rid}", headers=officer).status_code == 409


def test_compliant_bidder_is_verified_with_tiers_and_exemption(client, officer, shakti):
    report = submit_bid(client, shakti, demo_tender_id(client, officer), SHAKTI_COMPLIANT)
    assert report["bid"]["status"] == "UnderReview"
    s = states(report)
    assert set(s.values()) == {"VERIFIED"}, report["evaluations"]
    assert report["bid"]["suggestedDecision"] == "Compliant"
    gst = next(e for e in report["evaluations"] if e["ruleCode"] == "ELG-GST")
    assert gst["tier"] == "T1" and gst["asOfDate"] == "2026-12-30"
    emd = next(e for e in report["evaluations"] if e["ruleCode"] == "FIN-EMD")
    assert emd["exempted"] and "Udyam" in emd["explanation"]
    turnover = next(e for e in report["evaluations"] if e["ruleCode"] == "FIN-TURNOVER")
    assert turnover["tier"] == "T3"  # document evidence only, no authorised source for turnover


def test_cancelled_gst_before_due_date_is_non_compliant(client, officer, navachar):
    report = submit_bid(client, navachar, demo_tender_id(client, officer), NAVACHAR_CANCELLED_GST)
    s = states(report)
    assert s["ELG-GST"] == "NON_COMPLIANT"
    gst_check = next(v for v in report["verifications"] if v["source"] == "GST")
    assert gst_check["status"] == "Match" and gst_check["statusOnDate"] == "Cancelled"
    assert report["bid"]["suggestedDecision"] == "NonCompliant"
    assert report["bid"]["riskLevel"] == "High"


def test_document_contradicting_profile_is_discrepancy(client, officer, shakti):
    pages = [SHAKTI_COMPLIANT[0].replace("27AAECS1234K1ZD", "07AAACR5555K1Z4"), *SHAKTI_COMPLIANT[1:]]
    report = submit_bid(client, shakti, demo_tender_id(client, officer), pages)
    assert states(report)["ELG-GST"] == "DISCREPANCY"


def test_source_outage_goes_to_manual_review_then_override_and_decision(client, admin, officer, shakti):
    client.post("/api/admin/sources/GST/outage", headers=admin, params={"down": True})
    report = submit_bid(client, shakti, demo_tender_id(client, officer), SHAKTI_COMPLIANT)
    gst = next(e for e in report["evaluations"] if e["ruleCode"] == "ELG-GST")
    assert gst["state"] == "MANUAL_REVIEW" and "source_unavailable" in gst["flags"]
    assert report["bid"]["suggestedDecision"] == "NeedsClarification"

    bid_id = report["bid"]["id"]
    r = client.put(f"/api/bids/{bid_id}/evaluations/{gst['id']}/override", headers=officer,
                   json={"state": "VERIFIED", "reason": "Checked GST portal by phone, registration active"})
    assert r.status_code == 200 and r.json()["suggestedDecision"] == "Compliant"
    r = client.post(f"/api/bids/{bid_id}/decision", headers=officer,
                    json={"decision": "Compliant", "remarks": "All requirements met after manual GST check"})
    assert r.json()["status"] == "Decided"
    assert client.post(f"/api/bids/{bid_id}/decision", headers=officer,
                       json={"decision": "NonCompliant", "remarks": "trying to change it"}).status_code == 409

    chain = client.get("/api/audit/verify", headers=officer).json()
    assert chain["isIntact"] and chain["entriesChecked"] > 5
    actions = {e["action"] for e in client.get("/api/audit", headers=officer, params={"pageSize": 200}).json()["items"]}
    assert {"requirement.overridden", "bid.decided", "bid.evaluated", "source.outage_simulated"} <= actions


def test_cached_source_record_is_used_during_outage(client, admin, officer, shakti, navachar):
    tender = demo_tender_id(client, officer)
    submit_bid(client, shakti, tender, SHAKTI_COMPLIANT, simulate=True)  # warms the cache
    client.post("/api/admin/sources/GST/outage", headers=admin, params={"down": True})
    report = submit_bid(client, shakti, tender, SHAKTI_COMPLIANT)
    gst_check = next(v for v in report["verifications"] if v["source"] == "GST")
    assert gst_check["fromCache"] is True
    assert states(report)["ELG-GST"] == "VERIFIED"


def test_bidder_preflight_gives_fix_list_and_is_hidden_from_officers(client, officer, shakti):
    weak = [SHAKTI_COMPLIANT[0], SHAKTI_COMPLIANT[1].replace("Rs. 80 Lakh", "Rs. 10 Lakh")
            .replace("Rs. 55 Lakh", "Rs. 10 Lakh").replace("Rs. 45 Lakh", "Rs. 10 Lakh")]
    report = submit_bid(client, shakti, demo_tender_id(client, officer), weak, simulate=True)
    assert report["bid"]["isSimulation"]
    fixes = {f["ruleCode"]: f for f in report["fixes"]}
    assert "FIN-TURNOVER" in fixes and fixes["FIN-TURNOVER"]["isMandatory"]
    assert client.get(f"/api/bids/{report['bid']['id']}", headers=officer).status_code == 404
    # Nor in the audit log: the events stay in the hash chain but are not listed to staff.
    listed = client.get("/api/audit", headers=officer, params={"pageSize": 200}).json()["items"]
    assert not [e for e in listed if e["entityId"] == report["bid"]["id"]]
    assert client.get("/api/audit/verify", headers=officer).json()["isIntact"]


def test_copilot_answers_from_scoped_evidence(client, officer, shakti):
    report = submit_bid(client, shakti, demo_tender_id(client, officer), SHAKTI_COMPLIANT)
    r = client.post(f"/api/bids/{report['bid']['id']}/copilot", headers=officer,
                    json={"question": "What turnover did the bidder report for FY 2023-24?"})
    assert r.status_code == 200
    body = r.json()
    assert body["engine"] == "retrieval" and body["citations"]
    assert any("80 Lakh" in c["text"] for c in body["citations"])


def test_altered_gstin_is_caught_offline_as_discrepancy(client, officer, shakti):
    """A certificate whose GSTIN fails the check digit never reaches the registry and never passes."""
    import fitz

    from tests.conftest import demo_tender_id
    doc = fitz.open()
    doc.new_page().insert_textbox(fitz.Rect(56, 56, 540, 790), "Form GST REG-06\nGSTIN: 27AAECS1234K1Z5\n"
                                  "Legal Name: Shakti Enterprises Pvt Ltd", fontsize=11)
    data = doc.tobytes()
    tender = demo_tender_id(client, officer)
    bid = client.post(f"/api/tenders/{tender}/simulate", headers=shakti).json()
    client.post(f"/api/bids/{bid['id']}/documents", headers=shakti, files={"file": ("gst.pdf", data, "application/pdf")})
    client.post(f"/api/bids/{bid['id']}/submit", headers=shakti)
    report = client.get(f"/api/bids/{bid['id']}/report", headers=shakti).json()
    gst = next(e for e in report["evaluations"] if e["ruleCode"] == "ELG-GST")
    assert gst["state"] == "DISCREPANCY"
    check = next(v for v in report["verifications"] if v["source"] == "GST")
    assert check["status"] == "NotFound"


def test_registration_rejects_impossible_pan_and_gstin(client, shakti):
    r = client.post("/api/auth/register", json={"email": "x@y.in", "password": "Long#Password1", "fullName": "X Y",
                                                "organizationName": "X Pvt Ltd", "pan": "ABCDE1234F",
                                                "category": "MSE"})
    assert r.status_code == 422
    r = client.put("/api/organizations/me", headers=shakti, json={"legalName": "Shakti Enterprises Pvt Ltd",
                                                                  "gstin": "27AAECS1234K1Z5", "category": "MSE"})
    assert r.status_code == 422


def test_unreadable_page_blocks_a_profile_only_pass(client, officer, shakti, monkeypatch):
    """A page nobody could read may hold a contradicting identifier: profile data alone must not pass."""
    import fitz

    from app.ai import text_extraction
    from tests.conftest import demo_tender_id
    monkeypatch.setattr(text_extraction, "_ocr", lambda page: None)  # OCR unavailable
    doc = fitz.open()
    page = doc.new_page()
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 200, 60), False)
    pix.clear_with(255)
    page.insert_image(fitz.Rect(56, 56, 256, 116), pixmap=pix)  # an image-only "scan"
    tender = demo_tender_id(client, officer)
    bid = client.post(f"/api/tenders/{tender}/simulate", headers=shakti).json()
    client.post(f"/api/bids/{bid['id']}/documents", headers=shakti,
                files={"file": ("scan.pdf", doc.tobytes(), "application/pdf")})
    client.post(f"/api/bids/{bid['id']}/submit", headers=shakti)
    report = client.get(f"/api/bids/{bid['id']}/report", headers=shakti).json()
    gst = next(e for e in report["evaluations"] if e["ruleCode"] == "ELG-GST")
    assert gst["state"] == "MANUAL_REVIEW"


def _ocr_only_bid(client, officer, shakti, monkeypatch, shaky_word: str | None):
    """Uploads Shakti's compliant packet as image-only pages whose 'OCR' returns the real text."""
    from pathlib import Path

    import fitz

    from app.ai import text_extraction
    from tests.conftest import demo_tender_id
    sample = fitz.open(Path(__file__).resolve().parents[2] / "samples" / "bid_compliant.pdf")
    texts = [p.get_text() for p in sample]

    def fake_ocr(page):
        text = texts[page.number]
        words = [(w, 50.0 if w == shaky_word else 96.0) for w in text.split()]
        return text, words

    monkeypatch.setattr(text_extraction, "_ocr", fake_ocr)
    doc = fitz.open()
    for _ in texts:
        page = doc.new_page()
        pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 200, 60), False)
        pix.clear_with(255)
        page.insert_image(fitz.Rect(56, 56, 256, 116), pixmap=pix)
    tender = demo_tender_id(client, officer)
    bid = client.post(f"/api/tenders/{tender}/simulate", headers=shakti).json()
    client.post(f"/api/bids/{bid['id']}/documents", headers=shakti,
                files={"file": ("scan.pdf", doc.tobytes(), "application/pdf")})
    client.post(f"/api/bids/{bid['id']}/submit", headers=shakti)
    report = client.get(f"/api/bids/{bid['id']}/report", headers=shakti).json()
    return {e["ruleCode"]: e["state"] for e in report["evaluations"]}, texts


def test_low_confidence_ocr_word_cannot_verify_a_requirement(client, officer, shakti, monkeypatch):
    import re
    clear, texts = _ocr_only_bid(client, officer, shakti, monkeypatch, None)
    iso = next(c for c in clear if "ISO" in c)
    assert clear[iso] == "VERIFIED"  # read clearly, the scanned certificate still counts
    expiry = re.search(r"Valid\s*(?:Until|Till|Upto)\s*[:\-]?\s*(\S+)", "\n".join(texts), re.IGNORECASE).group(1)
    shaky, _ = _ocr_only_bid(client, officer, shakti, monkeypatch, expiry)
    assert shaky[iso] == "MANUAL_REVIEW"  # the expiry date itself was a shaky read
