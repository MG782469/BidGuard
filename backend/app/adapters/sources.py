"""Source adapters (GST, MCA, Udyam, EPFO) behind one interface, with a circuit breaker and a timestamped cache.

By default every source is a deterministic mock registry. GST can call a real authorised provider instead
(app/adapters/gst_provider.py, switched on by GST_PROVIDER_URL and GST_PROVIDER_KEY); MCA, Udyam and EPFO follow
the same interface, so they swap the same way without touching the verification or rule code.
Each record carries a status history, so the rule engine can ask "what was the status on the bid due date?".
"""

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from app.config import settings


class SourceUnavailable(Exception):
    pass


@dataclass
class SourceRecord:
    source: str
    identifier: str
    legal_name: str
    history: list[dict[str, str]]  # chronological status changes: {"status": "...", "from": "YYYY-MM-DD"}

    def to_json(self) -> dict[str, Any]:
        return {"source": self.source, "identifier": self.identifier, "legalName": self.legal_name,
                "history": self.history}

    @staticmethod
    def from_json(data: dict[str, Any]) -> "SourceRecord":
        return SourceRecord(data["source"], data["identifier"], data["legalName"], data["history"])


class SourceAdapter(ABC):
    name: str

    @abstractmethod
    def lookup(self, identifier: str) -> SourceRecord | None:
        """None when no record exists. Raises SourceUnavailable when the source cannot answer."""


# ------------------------------------------------------------------ mock registries

_ACTIVE_SINCE = lambda d: [{"status": "Active", "from": d}]  # noqa: E731

MOCK_RECORDS: dict[str, dict[str, tuple[str, list[dict[str, str]]]]] = {
    "GST": {
        "27AAECS1234K1ZD": ("Shakti Enterprises Pvt Ltd", _ACTIVE_SINCE("2019-04-01")),
        # The deck's example: the certificate is genuine, but the registration was cancelled before the due date.
        "29AABCN5678P1ZJ": ("Navachar Technologies Pvt Ltd",
                            [{"status": "Active", "from": "2020-07-01"}, {"status": "Cancelled", "from": "2026-12-01"}]),
        # Suspended only after the due date: it was Active on the date that matters.
        "24AAKCV4321M1Z4": ("Vardhan Infra Private Limited",
                            [{"status": "Active", "from": "2020-02-10"}, {"status": "Suspended", "from": "2027-01-10"}]),
        "29AABCZ9999Z1Z7": ("Zenith Supplies Pvt Ltd",
                            [{"status": "Active", "from": "2018-06-01"}, {"status": "Cancelled", "from": "2025-03-31"}]),
        "07AAACR5555K1Z4": ("Rathore Trading Company", _ACTIVE_SINCE("2017-09-01")),
        # Bidders on the closed demo tender GEM/2026/B/0874 (seeded so the officer dashboard has history).
        "33AAFCK2468L1ZB": ("Kaveri Systems Private Limited", _ACTIVE_SINCE("2016-08-01")),
        "09AAGCI1357Q1ZZ": ("Indus Networks Pvt Ltd", _ACTIVE_SINCE("2018-01-12")),
        "19AAHCP8642R1ZE": ("Prakash Electronics Pvt Ltd", _ACTIVE_SINCE("2019-10-03")),
        "10AALCB1122G1ZG": ("Bihar Computer House Pvt Ltd", _ACTIVE_SINCE("2015-05-20")),
        "08AAJFM7531T1ZE": ("Meghdoot Traders",
                            [{"status": "Active", "from": "2017-07-01"}, {"status": "Cancelled", "from": "2026-09-30"}]),
        "32AAKCS9753W1Z4": ("Saraswati Office Solutions Pvt Ltd", _ACTIVE_SINCE("2020-11-16")),
    },
    "MCA": {
        "U72900MH2019PTC123456": ("Shakti Enterprises Private Limited", _ACTIVE_SINCE("2019-02-11")),
        "U72200KA2020PTC234567": ("Navachar Technologies Private Limited", _ACTIVE_SINCE("2020-05-20")),
        "U45200GJ2020PTC345678": ("Vardhan Infra Private Limited", _ACTIVE_SINCE("2020-01-15")),
    },
    "UDYAM": {
        "UDYAM-MH-26-0012345": ("Shakti Enterprises Pvt Ltd", _ACTIVE_SINCE("2021-01-15")),
        "UDYAM-KA-03-0098765": ("Navachar Technologies Pvt Ltd", _ACTIVE_SINCE("2021-03-02")),
    },
    "EPFO": {
        "MHBAN0012345000": ("Shakti Enterprises Pvt Ltd", _ACTIVE_SINCE("2019-06-01")),
    },
}

_outages: set[str] = set()
_outage_lock = threading.Lock()


def set_outage(source: str, down: bool) -> None:
    """Demo control: simulate an outage of one mocked source."""
    with _outage_lock:
        (_outages.add if down else _outages.discard)(source.upper())


def outages() -> list[str]:
    with _outage_lock:
        return sorted(_outages)


class MockRegistryAdapter(SourceAdapter):
    def __init__(self, name: str) -> None:
        self.name = name

    def lookup(self, identifier: str) -> SourceRecord | None:
        if settings.source_latency_ms:
            time.sleep(settings.source_latency_ms / 1000)
        if self.name.upper() in outages():
            raise SourceUnavailable(f"{self.name} registry is not responding")
        entry = MOCK_RECORDS.get(self.name.upper(), {}).get(identifier.strip().upper())
        if entry is None:
            return None
        legal_name, history = entry
        return SourceRecord(self.name, identifier.strip().upper(), legal_name, [dict(h) for h in history])


# ------------------------------------------------------------------ circuit breaker


@dataclass
class CircuitBreaker:
    """Opens after `threshold` consecutive failures; while open, calls fail fast until `reset_after` seconds pass."""

    threshold: int = 3
    reset_after: float = 30.0
    failures: int = 0
    opened_at: float | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def allow(self) -> bool:
        with self._lock:
            if self.opened_at is None:
                return True
            if time.monotonic() - self.opened_at >= self.reset_after:
                return True  # half-open: let one call probe the source
            return False

    def record(self, success: bool) -> None:
        with self._lock:
            if success:
                self.failures, self.opened_at = 0, None
            else:
                self.failures += 1
                if self.failures >= self.threshold:
                    self.opened_at = time.monotonic()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half-open" if time.monotonic() - self.opened_at >= self.reset_after else "open"


ADAPTERS: dict[str, SourceAdapter] = {n: MockRegistryAdapter(n) for n in ("GST", "MCA", "Udyam", "EPFO")}


def _use_live_gst() -> None:
    from app.adapters.gst_provider import from_settings  # imported here: gst_provider imports this module

    live = from_settings()
    if live is not None:
        ADAPTERS["GST"] = live


_use_live_gst()


def source_modes() -> dict[str, str]:
    """Which sources are live and which are mocked, for the health endpoint and the UI."""
    return {n: ("mock" if isinstance(a, MockRegistryAdapter) else "live") for n, a in ADAPTERS.items()}
BREAKERS: dict[str, CircuitBreaker] = {n.upper(): CircuitBreaker() for n in ADAPTERS}


def adapter(name: str) -> SourceAdapter:
    return next(a for k, a in ADAPTERS.items() if k.upper() == name.upper())


def reset_for_tests() -> None:
    with _outage_lock:
        _outages.clear()
    for b in BREAKERS.values():
        b.record(True)
