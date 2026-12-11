"""Encrypted file storage in the database, for hosts without a persistent disk (BIDGUARD_STORAGE=db).

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    # 0001 builds the schema from the current models, so on a fresh database the table may already exist.
    if not sa.inspect(op.get_bind()).has_table("stored_objects"):
        op.create_table(
            "stored_objects",
            sa.Column("key", sa.String(300), primary_key=True),
            sa.Column("data", sa.LargeBinary(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    # Only background code (System) reads raw blobs; users reach files through the RLS-protected documents table.
    op.execute("ALTER TABLE stored_objects ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE stored_objects FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS stored_objects_system ON stored_objects")
    op.execute("CREATE POLICY stored_objects_system ON stored_objects "
               "USING (current_setting('app.role', true) = 'System') "
               "WITH CHECK (current_setting('app.role', true) = 'System')")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bidguard_app') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON stored_objects TO bidguard_app;
            END IF;
        END
        $$;
    """)


def downgrade() -> None:
    op.drop_table("stored_objects")
