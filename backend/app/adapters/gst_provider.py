"""Live GSTIN verification through an authorised provider (a GST Suvidha Provider or a KYC API vendor).

Turned on by settings, off by default:

    GST_PROVIDER_URL          request URL with a {gstin} placeholder, e.g. https://api.example.com/gst/{gstin}
    GST_PROVIDER_KEY          the API key (kept in the deployment's secret store, never in the repository)
    GST_PROVIDER_KEY_HEADER   header that carries the key (default x-api-key); "Authorization" sends "Bearer <key>"
    GST_PROVIDER_TIMEOUT_S    request timeout in seconds (default 8)
    GST_DEMO_MOCKS            true (default): the seeded demo GSTINs still answer from the mock registry

The official GST portal's taxpayer search sits behind a CAPTCHA, so automated checks go through a provider. Most
providers return the GSTN "search taxpayer" fields, often wrapped in an envelope: `lgnm` (legal name), `sts`
(status), `rgdt` (registration date) and `cxdt` (cancellation date). This adapter reads those fields and builds the
same status history the mock registry has, so the verification and rule code do not change.

Safety: anything the adapter cannot interpret is never a pass. A transport error, a 5xx, a rejected key or a
non-active status without a date raises SourceUnavailable, which the pipeline turns into MANUAL_REVIEW.
"""

from datetime import datetime
from typing import Any

import httpx

from app.adapters.sources import MOCK_RECORDS, MockRegistryAdapter, SourceAdapter, SourceRecord, SourceUnavailable, outages
from app.config import settings

_ENVELOPES = ("data", "result", "taxpayerInfo", "taxpayer_info", "response")
_ACTIVE = {"active", "act"}


def _iso(raw: Any) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _taxpayer(body: Any) -> dict[str, Any] | None:
    """Finds the object that carries the GSTN fields, at the top level or inside a common envelope."""
    stack = [body]
    for _ in range(3):
        nxt = []
        for node in stack:
            if isinstance(node, dict):
                if "lgnm" in node or "sts" in node:
                    return node
                nxt += [node[k] for k in _ENVELOPES if k in node]
        stack = nxt
    return None


def history_from(taxpayer: dict[str, Any]) -> list[dict[str, str]]:
    status = str(taxpayer.get("sts") or "").strip()
    registered = _iso(taxpayer.get("rgdt"))
    if not status or not registered:
        raise SourceUnavailable("GST provider returned no status or registration date")
    history = [{"status": "Active", "from": registered}]
    if status.lower() in _ACTIVE:
        return history
    changed = _iso(taxpayer.get("cxdt"))
    if not changed:
        # Without the date of the change we cannot say what the status was on the bid due date.
        raise SourceUnavailable(f"GST status is '{status}' but the provider gave no date for the change")
    history.append({"status": "Cancelled" if status.lower().startswith("cancel") else status.title(),
                    "from": changed})
    return history


class HttpGstAdapter(SourceAdapter):
    name = "GST"

    def __init__(self, url: str, key: str, key_header: str = "x-api-key", timeout: float = 8.0,
                 transport: httpx.BaseTransport | None = None, demo_mocks: bool = False) -> None:
        self.url, self.key, self.key_header, self.timeout = url, key, key_header, timeout
        self.demo = MockRegistryAdapter("GST") if demo_mocks else None
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def _headers(self) -> dict[str, str]:
        if self.key_header.lower() == "authorization":
            return {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        return {self.key_header: self.key, "Accept": "application/json"}

    def lookup(self, identifier: str) -> SourceRecord | None:
        if "GST" in outages():  # the demo outage switch works for the live adapter too
            raise SourceUnavailable("GST registry is not responding")
        gstin = identifier.strip().upper()
        if self.demo is not None and gstin in MOCK_RECORDS["GST"]:
            return self.demo.lookup(gstin)
        try:
            r = self._client.get(self.url.replace("{gstin}", gstin), headers=self._headers())
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"GST provider unreachable: {exc.__class__.__name__}") from exc
        if r.status_code == 404:
            return None
        if r.status_code in (401, 403):
            raise SourceUnavailable("GST provider rejected the API key")
        if r.status_code >= 400:
            raise SourceUnavailable(f"GST provider answered {r.status_code}")
        try:
            body = r.json()
        except ValueError as exc:
            raise SourceUnavailable("GST provider returned a non-JSON answer") from exc
        taxpayer = _taxpayer(body)
        if taxpayer is None:
            # Providers signal "no such GSTIN" in the body; anything else we cannot read is not a pass either.
            text = str(body).lower()
            if any(s in text for s in ("not found", "no record", "invalid gstin", "does not exist")):
                return None
            raise SourceUnavailable("GST provider answer has no taxpayer record")
        returned = str(taxpayer.get("gstin") or gstin).strip().upper()
        if returned != gstin:
            raise SourceUnavailable("GST provider answered for a different GSTIN")
        legal_name = str(taxpayer.get("lgnm") or taxpayer.get("tradeNam") or "").strip()
        return SourceRecord("GST", gstin, legal_name, history_from(taxpayer))


def from_settings() -> HttpGstAdapter | None:
    if not (settings.gst_provider_url and settings.gst_provider_key):
        return None
    return HttpGstAdapter(settings.gst_provider_url, settings.gst_provider_key, settings.gst_provider_key_header,
                          settings.gst_provider_timeout_s, demo_mocks=settings.gst_demo_mocks)
