"""ORM models. Columns that hold an organisation's data carry `org_id` so PostgreSQL row-level security can scope them."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db import Base

EMBEDDING_DIM = 256


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator):
    """Timezone-aware datetimes on every backend (SQLite drops the offset otherwise)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


class Embedding(TypeDecorator):
    """pgvector `vector(256)` on PostgreSQL, JSON elsewhere (tests)."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector
            return dialect.type_descriptor(Vector(EMBEDDING_DIM))
        return dialect.type_descriptor(JSON())

    def process_result_value(self, value, dialect):
        return None if value is None else [float(x) for x in value]


def _id() -> Mapped[str]:
    return mapped_column(String(36), primary_key=True, default=new_id)


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[str] = _id()
    legal_name: Mapped[str] = mapped_column(String(300))
    pan_enc: Mapped[str] = mapped_column(Text)  # field-level encrypted
    pan_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # keyed hash for lookups
    pan_last4: Mapped[str] = mapped_column(String(4))
    gstin: Mapped[str | None] = mapped_column(String(15))
    udyam_number: Mapped[str | None] = mapped_column(String(25))
    cin: Mapped[str | None] = mapped_column(String(21))
    epfo_code: Mapped[str | None] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(10))
    is_startup: Mapped[bool] = mapped_column(Boolean, default=False)
    dpiit_number: Mapped[str | None] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    credentials: Mapped[list["Credential"]] = relationship(back_populates="organization", cascade="all, delete-orphan")


class Credential(Base):
    __tablename__ = "credentials"
    id: Mapped[str] = _id()
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(40))
    number: Mapped[str] = mapped_column(String(80))
    issued_on: Mapped[date | None] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)
    organization: Mapped[Organization] = relationship(back_populates="credentials")


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = _id()
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10))
    org_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id"))
    password_hash: Mapped[str | None] = mapped_column(String(200))  # null for users who only sign in through external OIDC
    external_subject: Mapped[str | None] = mapped_column(String(200), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[str] = _id()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    family: Mapped[str] = mapped_column(String(36), index=True)  # rotation chain; reuse revokes the whole family
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Tender(Base):
    __tablename__ = "tenders"
    id: Mapped[str] = _id()
    gem_bid_number: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(100))
    estimated_value: Mapped[float] = mapped_column(Float)
    emd_amount: Mapped[float] = mapped_column(Float, default=0)
    bid_end_date: Mapped[date] = mapped_column(Date)
    freshness_days: Mapped[int] = mapped_column(Integer, default=7)  # max age of a source check used for a verdict
    status: Mapped[str] = mapped_column(String(20), default="Draft")
    tender_document_id: Mapped[str | None] = mapped_column(String(36))
    extraction_engine: Mapped[str | None] = mapped_column(String(20))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Rule(Base):
    """One tender requirement as Compliance-as-Code. AI drafts it; it only counts once an officer approves it."""

    __tablename__ = "rules"
    __table_args__ = (UniqueConstraint("tender_id", "code"),)
    id: Mapped[str] = _id()
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(20))
    is_mandatory: Mapped[bool] = mapped_column(Boolean, default=True)
    weight: Mapped[float] = mapped_column(Float, default=1)
    expression: Mapped[dict[str, Any]] = mapped_column(JSON)
    as_of: Mapped[str] = mapped_column(String(40), default="$bidEndDate")  # date the rule is evaluated at
    source_clause: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(Integer)
    exemption_kind: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(10), default="AiDraft")
    drafted_by: Mapped[str] = mapped_column(String(20), default="officer")  # llm | heuristic | officer
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Bid(Base):
    __tablename__ = "bids"
    id: Mapped[str] = _id()
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    is_simulation: Mapped[bool] = mapped_column(Boolean, default=False)  # bidder pre-flight; invisible to officers
    status: Mapped[str] = mapped_column(String(20), default="Uploaded")
    submitted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    overall_score: Mapped[float | None] = mapped_column(Float)
    suggested_decision: Mapped[str | None] = mapped_column(String(20))
    risk_level: Mapped[str | None] = mapped_column(String(10))
    risk_reasons: Mapped[list[str] | None] = mapped_column(JSON)
    decision: Mapped[str | None] = mapped_column(String(20))
    decision_remarks: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    processing_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = _id()
    tender_id: Mapped[str | None] = mapped_column(ForeignKey("tenders.id"), index=True)
    bid_id: Mapped[str | None] = mapped_column(ForeignKey("bids.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id"), index=True)  # null for tender documents
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str | None] = mapped_column(String(60))
    extraction_status: Mapped[str] = mapped_column(String(12), default="Pending")
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    signed: Mapped[bool] = mapped_column(Boolean, default=False)
    injection_flags: Mapped[list[str] | None] = mapped_column(JSON)
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    id: Mapped[str] = _id()
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    bid_id: Mapped[str] = mapped_column(ForeignKey("bids.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    key: Mapped[str] = mapped_column(String(60))
    value: Mapped[str] = mapped_column(String(500))
    confidence: Mapped[float] = mapped_column(Float)
    page: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSON)
    tier: Mapped[str] = mapped_column(String(2))
    engine: Mapped[str] = mapped_column(String(20))


class SourceCheck(Base):
    """One identifier checked at an authorised source (mocked), with the status as of the rule's date."""

    __tablename__ = "source_checks"
    id: Mapped[str] = _id()
    bid_id: Mapped[str] = mapped_column(ForeignKey("bids.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    source: Mapped[str] = mapped_column(String(12))
    identifier: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(15))
    registered_name: Mapped[str | None] = mapped_column(String(300))
    name_score: Mapped[float | None] = mapped_column(Float)
    status_as_of: Mapped[str | None] = mapped_column(String(20))  # Active / Cancelled / Suspended on as_of_date
    as_of_date: Mapped[date] = mapped_column(Date)
    record: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    from_cache: Mapped[bool] = mapped_column(Boolean, default=False)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    checked_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class SourceCache(Base):
    """Timestamped adapter cache: lets verification continue briefly through a source outage."""

    __tablename__ = "source_cache"
    source: Mapped[str] = mapped_column(String(12), primary_key=True)
    identifier: Mapped[str] = mapped_column(String(40), primary_key=True)
    record: Mapped[dict[str, Any]] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class RequirementResult(Base):
    __tablename__ = "requirement_results"
    __table_args__ = (UniqueConstraint("bid_id", "rule_id"),)
    id: Mapped[str] = _id()
    bid_id: Mapped[str] = mapped_column(ForeignKey("bids.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("rules.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(15), default="PENDING")
    tier: Mapped[str | None] = mapped_column(String(2))
    flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    explanation: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    exempted: Mapped[bool] = mapped_column(Boolean, default=False)
    as_of_date: Mapped[date | None] = mapped_column(Date)
    override_state: Mapped[str | None] = mapped_column(String(15))
    override_reason: Mapped[str | None] = mapped_column(Text)
    overridden_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    overridden_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    evaluated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)

    @property
    def effective_state(self) -> str:
        return self.override_state or self.state


class AuditEvent(Base):
    """Append-only, SHA-256 hash-chained. PostgreSQL also blocks UPDATE/DELETE with a trigger."""

    __tablename__ = "audit_events"
    id: Mapped[str] = _id()
    sequence: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    actor_id: Mapped[str | None] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str] = mapped_column(String(36))
    payload_json: Mapped[str] = mapped_column(Text)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = _id()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    reference_id: Mapped[str | None] = mapped_column(String(36))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Chunk(Base):
    """Retrieval unit for the copilot. Tender chunks have no org; bid chunks belong to one bidder (RLS-scoped)."""

    __tablename__ = "chunks"
    id: Mapped[str] = _id()
    tender_id: Mapped[str] = mapped_column(ForeignKey("tenders.id", ondelete="CASCADE"), index=True)
    bid_id: Mapped[str | None] = mapped_column(ForeignKey("bids.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Embedding)


class ExtractionCache(Base):
    """Idempotency for jobs: the same document bytes are never parsed twice."""

    __tablename__ = "extraction_cache"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class StoredObject(Base):
    """Encrypted file bytes, for deployments with no persistent disk or object store (BIDGUARD_STORAGE=db)."""

    __tablename__ = "stored_objects"
    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
