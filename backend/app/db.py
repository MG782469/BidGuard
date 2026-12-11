"""Database engine, sessions and the row-level-security context.

On PostgreSQL every transaction starts by setting `app.role` and `app.org_id` from the session's access context.
The RLS policies in the migration read those settings, so a bidder's query can only see its own organisation's
bids, documents, evidence and copilot chunks even if application code forgets a filter.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _):  # SQLite ignores foreign keys unless asked
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        return engine
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@dataclass(frozen=True)
class AccessContext:
    """Who the current transaction runs for. `System` is used by background jobs."""

    role: str
    org_id: str | None = None


SYSTEM = AccessContext("System")


@event.listens_for(Session, "after_begin")
def _apply_rls_context(session: Session, _transaction, connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    ctx: AccessContext = session.info.get("access", AccessContext("Anonymous"))
    connection.execute(
        text("SELECT set_config('app.role', :role, true), set_config('app.org_id', :org, true)"),
        {"role": ctx.role, "org": ctx.org_id or ""},
    )


def new_session(access: AccessContext = SYSTEM) -> Session:
    session = SessionLocal()
    session.info["access"] = access
    return session


def get_db() -> Iterator[Session]:
    """Request-scoped session. The auth dependency narrows its access context once the caller is known."""
    session = new_session(AccessContext("Anonymous"))
    try:
        yield session
    finally:
        session.close()
