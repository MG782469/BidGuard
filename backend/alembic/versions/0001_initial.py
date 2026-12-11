"""Initial schema with pgvector, row-level security and an append-only audit log.

Revision ID: 0001
Revises:
"""
from alembic import op

from app.db import Base
import app.models  # noqa: F401

revision = "0001"
down_revision = None

APP_ROLE = "bidguard_app"  # created by deploy/postgres-init.sql; never owns tables, so RLS applies to it

# Tables holding one organisation's data. Officers, admins and background jobs ("System") see all rows;
# a bidder sees only rows of its own organisation. Tender-level rows (org_id IS NULL) are shared.
_ORG_TABLES = {
    "bids": "org_id::text = current_setting('app.org_id', true)",
    "documents": "org_id IS NULL OR org_id::text = current_setting('app.org_id', true)",
    "extracted_fields": "org_id::text = current_setting('app.org_id', true)",
    "source_checks": "org_id::text = current_setting('app.org_id', true)",
    "requirement_results": "org_id::text = current_setting('app.org_id', true)",
    "chunks": "org_id IS NULL OR org_id::text = current_setting('app.org_id', true)",
    "credentials": "org_id::text = current_setting('app.org_id', true)",
    "organizations": "id::text = current_setting('app.org_id', true)",
}
_STAFF = "current_setting('app.role', true) IN ('Officer', 'Admin', 'System')"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    Base.metadata.create_all(bind=op.get_bind())

    op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)")

    for table, own_rows in _ORG_TABLES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        staff = _STAFF
        if table == "bids":
            # Officers never see a bidder's pre-flight simulations, enforced in the database as well.
            staff = ("(current_setting('app.role', true) = 'System' OR (current_setting('app.role', true) "
                     "IN ('Officer', 'Admin') AND NOT is_simulation))")
        op.execute(f"CREATE POLICY {table}_access ON {table} USING ({staff} OR {own_rows}) "
                   f"WITH CHECK ({_STAFF} OR {own_rows})")
    # Self-registration creates an organisation before the caller has one.
    op.execute("CREATE POLICY organizations_register ON organizations FOR INSERT WITH CHECK (true)")

    op.execute("""
        CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only();
    """)

    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                GRANT USAGE ON SCHEMA public TO {APP_ROLE};
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE};
                REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM {APP_ROLE};
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE};
            END IF;
        END
        $$;
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_update ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_append_only")
    Base.metadata.drop_all(bind=op.get_bind())
