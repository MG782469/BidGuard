import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="bidguard-test-"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
    "BIDGUARD_DATA_DIR": str(_TMP / "data"),
    "PASSWORD_HASH_ITERATIONS": "1000",
    "RATE_LIMIT_ENABLED": "false",
    "SEED_DEMO": "true",
    "BIDGUARD_LLM_MODEL": "",
})
os.environ.pop("REDIS_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fitz  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.adapters import sources  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security import ratelimit  # noqa: E402
from app.seed import seed  # noqa: E402

PASSWORDS = {"admin@bidguard.local": "Admin#BidGuard2026", "officer@bidguard.local": "Officer#BidGuard2026",
             "bidder@shakti.local": "Bidder#BidGuard2026", "bidder@navachar.local": "Bidder#BidGuard2026"}


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    seed()
    sources.reset_for_tests()
    ratelimit.reset()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORDS[email]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['accessToken']}"}


@pytest.fixture
def officer(client):
    return login(client, "officer@bidguard.local")


@pytest.fixture
def admin(client):
    return login(client, "admin@bidguard.local")


@pytest.fixture
def shakti(client):
    return login(client, "bidder@shakti.local")


@pytest.fixture
def navachar(client):
    return login(client, "bidder@navachar.local")


def make_pdf(pages: list[str]) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(56, 56, 540, 790), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


SHAKTI_COMPLIANT = [
    """Form GST REG-06 - Registration Certificate
GSTIN: 27AAECS1234K1Z5
Legal Name: Shakti Enterprises Pvt Ltd
Udyam Registration Number: UDYAM-MH-26-0012345""",
    """Certificate from Chartered Accountant - Annual Turnover
FY 2021-22   Rs. 45 Lakh
FY 2022-23   Rs. 55 Lakh
FY 2023-24   Rs. 80 Lakh
The bidder has 7 years of experience in supply of IT hardware.""",
    """ISO 9001:2015 Certificate
Certificate No: QMS-IN-2291
Valid Until: 31/12/2027
Manufacturer's Authorization Form (OEM authorisation) from Dell India enclosed.""",
]

NAVACHAR_CANCELLED_GST = [
    """Form GST REG-06 - Registration Certificate
GSTIN: 29AABCN5678P1Z2
Legal Name: Navachar Technologies Pvt Ltd
Udyam Registration Number: UDYAM-KA-03-0098765""",
    SHAKTI_COMPLIANT[1],
    SHAKTI_COMPLIANT[2],
]


def demo_tender_id(client, officer) -> str:
    r = client.get("/api/tenders", params={"search": "GEM/2026/B/1001"}, headers=officer)
    return r.json()["items"][0]["id"]


def submit_bid(client, headers, tender_id: str, pages: list[str], simulate: bool = False, doc_type: str | None = None,
               raw: bytes | None = None) -> dict:
    path = f"/api/tenders/{tender_id}/{'simulate' if simulate else 'bids'}"
    bid = client.post(path, headers=headers).json()
    data = {"docType": doc_type} if doc_type else {}
    r = client.post(f"/api/bids/{bid['id']}/documents", headers=headers,
                    files={"file": ("evidence.pdf", raw or make_pdf(pages), "application/pdf")}, data=data)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/bids/{bid['id']}/submit", headers=headers)
    assert r.status_code == 200, r.text
    return client.get(f"/api/bids/{bid['id']}/report", headers=headers).json()


def states(report: dict) -> dict[str, str]:
    return {e["ruleCode"]: e["effectiveState"] for e in report["evaluations"]}
