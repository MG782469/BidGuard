"""The live GST adapter against a fake provider: field mapping, failure handling and the full bid flow."""

import httpx
import pytest
from sqlalchemy import delete

from app.adapters import sources
from app.adapters.gst_provider import HttpGstAdapter
from app.adapters.sources import SourceUnavailable
from app.db import SYSTEM, new_session
from app.models import SourceCache
from tests.conftest import SHAKTI_COMPLIANT, demo_tender_id, states, submit_bid

SHAKTI = "27AAECS1234K1ZD"


def provider(records: dict[str, tuple[int, object]], seen: list | None = None) -> httpx.MockTransport:
    """A fake provider: GSTIN -> (HTTP status, JSON body). Unknown GSTINs answer 404."""
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        gstin = request.url.path.rsplit("/", 1)[-1]
        status, body = records.get(gstin, (404, {"error": "GSTIN not found"}))
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handle)


def gstn(sts: str, rgdt: str = "01/07/2017", cxdt: str = "", gstin: str = SHAKTI) -> dict:
    """The GSTN 'search taxpayer' shape most providers return, wrapped in a typical envelope."""
    return {"status": "success", "data": {"gstin": gstin, "lgnm": "SHAKTI ENTERPRISES PRIVATE LIMITED",
                                          "tradeNam": "SHAKTI ENTERPRISES", "sts": sts, "rgdt": rgdt, "cxdt": cxdt}}


def adapter_for(records, seen=None, header="x-api-key") -> HttpGstAdapter:
    return HttpGstAdapter("https://provider.test/gst/{gstin}", "test-key", header, 2,
                          transport=provider(records, seen))


def test_active_record_maps_to_history_and_sends_the_key():
    seen = []
    record = adapter_for({SHAKTI: (200, gstn("Active"))}, seen).lookup(SHAKTI.lower())
    assert record.legal_name == "SHAKTI ENTERPRISES PRIVATE LIMITED"
    assert record.history == [{"status": "Active", "from": "2017-07-01"}]
    assert seen[0].headers["x-api-key"] == "test-key"
    bearer = []
    adapter_for({SHAKTI: (200, gstn("Active"))}, bearer, header="Authorization").lookup(SHAKTI)
    assert bearer[0].headers["Authorization"] == "Bearer test-key"


def test_cancelled_record_keeps_the_date_it_changed():
    record = adapter_for({SHAKTI: (200, gstn("Cancelled", cxdt="30/09/2026"))}).lookup(SHAKTI)
    assert record.history == [{"status": "Active", "from": "2017-07-01"}, {"status": "Cancelled", "from": "2026-09-30"}]


def test_unknown_gstin_is_not_found():
    assert adapter_for({}).lookup(SHAKTI) is None


@pytest.mark.parametrize("answer", [
    (500, {"error": "upstream"}),                      # provider down
    (401, {"error": "bad key"}),                       # key rejected
    (200, {"status": "success", "data": {}}),          # no taxpayer record we can read
    (200, gstn("Suspended")),                          # not active, and no date for the change
    (200, gstn("Active", gstin="29AABCN5678P1ZJ")),    # answer is for a different GSTIN
])
def test_anything_unreadable_is_unavailable_never_a_pass(answer):
    with pytest.raises(SourceUnavailable):
        adapter_for({SHAKTI: answer}).lookup(SHAKTI)


def test_network_error_is_unavailable():
    def boom(request):
        raise httpx.ConnectTimeout("timed out")
    adapter = HttpGstAdapter("https://provider.test/gst/{gstin}", "k", transport=httpx.MockTransport(boom))
    with pytest.raises(SourceUnavailable):
        adapter.lookup(SHAKTI)


@pytest.fixture
def live_gst(monkeypatch):
    """Swaps the GST source for the live adapter and clears cached GST answers, as a real deployment would see."""
    def use(records):
        monkeypatch.setitem(sources.ADAPTERS, "GST", adapter_for(records))
        with new_session(SYSTEM) as db:
            db.execute(delete(SourceCache).where(SourceCache.source == "GST"))
            db.commit()
        sources.reset_for_tests()
    yield use
    with new_session(SYSTEM) as db:
        db.execute(delete(SourceCache).where(SourceCache.source == "GST"))
        db.commit()


def test_bid_flow_with_the_live_adapter(client, officer, shakti, live_gst):
    tender = demo_tender_id(client, officer)
    live_gst({SHAKTI: (200, gstn("Active"))})
    report = submit_bid(client, shakti, tender, SHAKTI_COMPLIANT, simulate=True)
    assert states(report)["ELG-GST"] == "VERIFIED"
    assert client.get("/health").json()["sources"]["GST"] == "live"

    live_gst({SHAKTI: (200, gstn("Cancelled", cxdt="01/01/2026"))})  # cancelled before the bid due date
    assert states(submit_bid(client, shakti, tender, SHAKTI_COMPLIANT, simulate=True))["ELG-GST"] == "NON_COMPLIANT"

    live_gst({SHAKTI: (500, {"error": "upstream"})})
    assert states(submit_bid(client, shakti, tender, SHAKTI_COMPLIANT, simulate=True))["ELG-GST"] == "MANUAL_REVIEW"


def test_demo_gstins_stay_on_the_mock_while_real_ones_go_live():
    seen = []
    real = "29AAGCB7383J1Z4"
    adapter = HttpGstAdapter("https://provider.test/gst/{gstin}", "k", transport=provider(
        {real: (200, gstn("Active", gstin=real))}, seen), demo_mocks=True)
    assert adapter.lookup(SHAKTI).legal_name  # answered by the mock registry
    assert seen == []
    assert adapter.lookup(real).history == [{"status": "Active", "from": "2017-07-01"}]
    assert len(seen) == 1

