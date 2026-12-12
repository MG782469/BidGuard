"""PostgreSQL-only checks, run in CI against pgvector/pgvector:pg16 after `alembic upgrade head`.

The app connects as `bidguard_app` (not the table owner, not a superuser), so every query below is subject to the
row-level security policies from migration 0001. These tests talk to the database directly, below the API, to show
that the isolation holds even if an API-layer check were missing.
"""

import os
import sys
from pathlib import Path

import fitz
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("PASSWORD_HASH_ITERATIONS", "1000")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ["BIDGUARD_LLM_MODEL"] = ""

from app.config import settings  # noqa: E402
from app.db import SYSTEM, AccessContext, new_session  # noqa: E402
from app.models import AuditEvent, Bid, Organization, Tender  # noqa: E402
from app.seed import seed  # noqa: E402

pytestmark = pytest.mark.skipif(not settings.is_postgres, reason="needs PostgreSQL")


@pytest.fixture(scope="module", autouse=True)
def data():
    seed()
    with new_session(SYSTEM) as db:
        orgs = {o.legal_name.split()[0]: o.id for o in db.execute(select(Organization)).scalars()}
        tender = db.execute(select(Tender).where(Tender.gem_bid_number == "GEM/2026/B/1001")).scalar_one()
        db.add_all([Bid(tender_id=tender.id, org_id=orgs["Shakti"]),
                    Bid(tender_id=tender.id, org_id=orgs["Navachar"]),
                    Bid(tender_id=tender.id, org_id=orgs["Navachar"], is_simulation=True)])
        db.commit()
    return {"orgs": orgs, "tender": tender.id}


def bids_seen(ctx: AccessContext) -> list[Bid]:
    with new_session(ctx) as db:
        return list(db.execute(select(Bid)).scalars())


def test_connected_as_non_owner_without_bypassrls():
    with new_session(SYSTEM) as db:
        role, bypass, superuser = db.execute(text(
            "SELECT current_user, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user")).one()
    assert role == "bidguard_app" and not bypass and not superuser


def test_bidder_sees_only_its_own_organisation(data):
    shakti = data["orgs"]["Shakti"]
    seen = bids_seen(AccessContext("Bidder", shakti))
    assert seen and {b.org_id for b in seen} == {shakti}


def test_anonymous_sees_nothing():
    assert bids_seen(AccessContext("Anonymous")) == []


def test_officer_never_sees_simulations(data):
    seen = [b for b in bids_seen(AccessContext("Officer")) if b.tender_id == data["tender"]]
    assert len(seen) == 2 and not any(b.is_simulation for b in seen)


def test_bidder_cannot_write_into_another_organisation(data):
    with new_session(AccessContext("Bidder", data["orgs"]["Shakti"])) as db:
        db.add(Bid(tender_id=data["tender"], org_id=data["orgs"]["Navachar"]))
        with pytest.raises((ProgrammingError, DBAPIError)):
            db.commit()


def test_bidder_cannot_read_another_organisations_profile(data):
    with new_session(AccessContext("Bidder", data["orgs"]["Shakti"])) as db:
        names = [o.legal_name for o in db.execute(select(Organization)).scalars()]
    assert names == ["Shakti Enterprises Pvt Ltd"]


def test_audit_log_is_append_only():
    with new_session(SYSTEM) as db:
        assert db.execute(select(AuditEvent)).first()
        with pytest.raises((ProgrammingError, DBAPIError)):
            db.execute(text("UPDATE audit_events SET action = 'tampered'"))
            db.commit()
    with new_session(SYSTEM) as db:
        with pytest.raises((ProgrammingError, DBAPIError)):
            db.execute(text("DELETE FROM audit_events"))
            db.commit()


def test_full_flow_and_pgvector_copilot_through_the_api():
    from fastapi.testclient import TestClient

    from app.main import app

    doc = fitz.open()
    for t in ["GSTIN: 27AAECS1234K1ZD\nLegal Name: Shakti Enterprises Pvt Ltd\nUdyam Registration Number: "
              "UDYAM-MH-26-0012345",
              "FY 2021-22 Rs. 45 Lakh\nFY 2022-23 Rs. 55 Lakh\nFY 2023-24 Rs. 80 Lakh\n"
              "The bidder has 7 years of experience in supply of IT hardware.",
              "ISO 9001:2015 Certificate\nCertificate No: QMS-IN-2291\nValid Until: 31/12/2027\n"
              "Manufacturer's Authorization Form (OEM authorisation) from Dell India enclosed."]:
        doc.new_page().insert_textbox(fitz.Rect(56, 56, 540, 790), t, fontsize=11)
    pdf = doc.tobytes()

    with TestClient(app) as client:
        def login(email, pw):
            r = client.post("/api/auth/login", json={"email": email, "password": pw})
            return {"Authorization": f"Bearer {r.json()['accessToken']}"}
        shakti = login("bidder@shakti.local", "Bidder#BidGuard2026")
        officer = login("officer@bidguard.local", "Officer#BidGuard2026")
        tender = client.get("/api/tenders", headers=shakti).json()["items"][0]["id"]
        bid = client.post(f"/api/tenders/{tender}/simulate", headers=shakti).json()
        assert client.post(f"/api/bids/{bid['id']}/documents", headers=shakti,
                           files={"file": ("e.pdf", pdf, "application/pdf")}).status_code == 200
        assert client.post(f"/api/bids/{bid['id']}/submit", headers=shakti).status_code == 200
        report = client.get(f"/api/bids/{bid['id']}/report", headers=shakti).json()
        assert {e["state"] for e in report["evaluations"]} == {"VERIFIED"}
        answer = client.post(f"/api/bids/{bid['id']}/copilot", headers=shakti,
                             json={"question": "What turnover was reported for FY 2023-24?"}).json()
        assert answer["citations"]
        # The officer cannot open the bidder's private simulation, at the API or the database layer.
        assert client.get(f"/api/bids/{bid['id']}", headers=officer).status_code == 404
        assert client.get("/api/audit/verify", headers=officer).json()["isIntact"]
