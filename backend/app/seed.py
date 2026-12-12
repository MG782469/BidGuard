"""Development seed: demo accounts, two bidder organisations and one published tender with approved rules.

Passwords come from SEED_*_PASSWORD environment variables; the defaults are for local demos only.
"""

import os
from datetime import date

from sqlalchemy import select

from app.ai.heuristic_rules import extract_rules
from app.db import new_session
from app.domain.states import OrgCategory, Role, RuleStatus, TenderStatus
from app.models import Organization, Rule, Tender, User, utcnow
from app.security.crypto import encrypt_text, keyed_hash
from app.security.passwords import hash_password
from app.services import audit

DEMO_TENDER_TEXT = [
    """GeM Bid Document - Supply of 200 Laptops
Ministry of Example, Procurement Division
Eligibility Criteria:
1. Minimum Average Annual Turnover of the bidder during the last three years should be Rs. 50 Lakh.
2. The bidder must have at least 3 years of experience in supply of similar goods.
3. The bidder must hold an active GST registration (GSTIN) on the bid due date.""",
    """Technical and Commercial Requirements:
4. The bidder shall possess a valid ISO 9001 certificate.
5. OEM Authorization certificate from the manufacturer is mandatory.
6. Earnest Money Deposit (EMD) of Rs 2,40,000 is required. MSEs registered under Udyam are exempted.""",
]

ORGS = [
    # (legal name, PAN, category, gstin, udyam, cin, epfo, user email, user name)
    ("Shakti Enterprises Pvt Ltd", "AAECS1234K", OrgCategory.MSE, "27AAECS1234K1ZD", "UDYAM-MH-26-0012345",
     "U72900MH2019PTC123456", "MHBAN0012345000", "bidder@shakti.local", "Ravi Kulkarni"),
    ("Navachar Technologies Pvt Ltd", "AABCN5678P", OrgCategory.MSE, "29AABCN5678P1ZJ", "UDYAM-KA-03-0098765",
     "U72200KA2020PTC234567", None, "bidder@navachar.local", "Meera Iyer"),
    # Large firm (no EMD exemption); its GST is suspended only after the due date, so it is still verified.
    ("Vardhan Infra Private Limited", "AAKCV4321M", OrgCategory.LARGE, "24AAKCV4321M1Z4", None,
     "U45200GJ2020PTC345678", None, "bidder@vardhan.local", "Arjun Mehta"),
]


def _user(db, email: str, name: str, role: str, password: str, org_id: str | None = None) -> User:
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None:
        user = User(email=email, full_name=name, role=role, org_id=org_id, password_hash=hash_password(password))
        db.add(user)
        db.flush()
    return user


def seed() -> None:
    with new_session() as db:
        if not db.execute(select(User).limit(1)).first():
            _seed_base(db)
        _sync_demo_identifiers(db)
        from app.demo_history import seed_history
        seed_history(db)


# After the Round 2 deadline (17 Dec) and through the finale (19-20 Dec 2026), so judges can still place an official
# bid. The demo stories are unchanged: Navachar's GST is cancelled before it (1 Dec), Vardhan's suspended after it
# (10 Jan 2027).
DEMO_DUE = date(2026, 12, 30)


def _sync_demo_identifiers(db) -> None:
    """Brings older demo databases up to date: GSTINs with valid check digits and the current demo due date."""
    for _name, pan, _cat, gstin, *_ in ORGS:
        org = db.execute(select(Organization).where(Organization.pan_hash == keyed_hash(pan))).scalar_one_or_none()
        if org is not None and org.gstin != gstin:
            org.gstin = gstin
    demo = db.execute(select(Tender).where(Tender.gem_bid_number == "GEM/2026/B/1001")).scalar_one_or_none()
    if demo is not None and demo.bid_end_date < DEMO_DUE:
        demo.bid_end_date = DEMO_DUE
    db.commit()


def _seed_base(db) -> None:
    _user(db, "admin@bidguard.local", "Asha Verma", Role.ADMIN, os.getenv("SEED_ADMIN_PASSWORD", "Admin#BidGuard2026"))
    officer = _user(db, "officer@bidguard.local", "Vikram Singh", Role.OFFICER,
                    os.getenv("SEED_OFFICER_PASSWORD", "Officer#BidGuard2026"))
    for name, pan, cat, gstin, udyam, cin, epfo, email, person in ORGS:
        org = Organization(legal_name=name, pan_enc=encrypt_text(pan), pan_hash=keyed_hash(pan), pan_last4=pan[-4:],
                           category=cat, gstin=gstin, udyam_number=udyam, cin=cin, epfo_code=epfo)
        db.add(org)
        db.flush()
        _user(db, email, person, Role.BIDDER, os.getenv("SEED_BIDDER_PASSWORD", "Bidder#BidGuard2026"), org.id)

    tender = Tender(gem_bid_number="GEM/2026/B/1001", title="Supply of 200 Laptops", category="IT Hardware",
                    estimated_value=12_000_000, emd_amount=240_000, bid_end_date=DEMO_DUE,
                    freshness_days=7, status=TenderStatus.PUBLISHED, created_by=officer.id,
                    published_at=utcnow(), extraction_engine="heuristic")
    db.add(tender)
    db.flush()
    for d in extract_rules(DEMO_TENDER_TEXT):
        db.add(Rule(tender_id=tender.id, code=d.code, title=d.title, category=d.category,
                    is_mandatory=d.is_mandatory, weight=d.weight, expression=d.expression,
                    source_clause=d.source_clause, source_page=d.source_page, exemption_kind=d.exemption_kind,
                    status=RuleStatus.APPROVED, drafted_by="heuristic", approved_by=officer.id,
                    approved_at=utcnow()))
    audit.record(db, None, "system.seeded", "System", "-", {"tender": tender.gem_bid_number})
    db.commit()
