"""Hash-chained audit log: hash(n) = SHA256(canonical(n) | hash(n-1)). Editing or deleting a past entry breaks the chain.

Callers add the event in the same session as the change it records and commit once, so the verdict and its audit
event land atomically (unit of work).
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import AuditEvent, utcnow

GENESIS = "0" * 64
_LOCK_KEY = 7_734_221  # pg advisory lock id serialising appends


def _canonical(sequence: int, prev_hash: str, ts: datetime, actor: str | None, action: str, entity_type: str,
               entity_id: str, payload_json: str) -> str:
    return "|".join([str(sequence), prev_hash, ts.astimezone(UTC).isoformat(), actor or "-", action, entity_type, entity_id,
                     payload_json])


def compute_hash(e: AuditEvent) -> str:
    raw = _canonical(e.sequence, e.prev_hash, e.timestamp, e.actor_id, e.action, e.entity_type, e.entity_id,
                     e.payload_json)
    return hashlib.sha256(raw.encode()).hexdigest()


def record(db: Session, actor_id: str | None, action: str, entity_type: str, entity_id: str,
           payload: dict[str, Any] | None = None) -> AuditEvent:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
    db.flush()
    last = db.execute(select(AuditEvent).order_by(AuditEvent.sequence.desc()).limit(1)).scalar_one_or_none()
    ts = utcnow()
    event = AuditEvent(sequence=(last.sequence + 1) if last else 1, prev_hash=last.hash if last else GENESIS,
                       timestamp=ts, actor_id=actor_id, action=action, entity_type=entity_type, entity_id=entity_id,
                       payload_json=json.dumps(payload or {}, sort_keys=True, default=str, ensure_ascii=False))
    event.hash = compute_hash(event)
    db.add(event)
    db.flush()
    return event


def verify(db: Session) -> dict[str, Any]:
    expected_prev, checked = GENESIS, 0
    for event in db.execute(select(AuditEvent).order_by(AuditEvent.sequence)).scalars():
        checked += 1
        if event.prev_hash != expected_prev or compute_hash(event) != event.hash:
            return {"isIntact": False, "entriesChecked": checked, "firstBrokenEntryId": event.id,
                    "firstBrokenSequence": event.sequence}
        expected_prev = event.hash
    return {"isIntact": True, "entriesChecked": checked, "firstBrokenEntryId": None, "firstBrokenSequence": None}


def count(db: Session) -> int:
    return db.execute(select(func.count()).select_from(AuditEvent)).scalar_one()
