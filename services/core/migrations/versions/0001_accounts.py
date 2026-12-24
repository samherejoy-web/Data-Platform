"""Account settings, saved views and the audit log.

Every table with an account_id column must have forced row security. A test checks this.
pl_app gets only the rights that each table names here.
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _force_row_security(table: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute("GRANT USAGE ON SCHEMA core TO pl_app")

    op.execute("""
        CREATE TABLE core.account_settings (
            account_id text PRIMARY KEY,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'suspended')),
            approved_at timestamptz,
            daily_export_limit integer CHECK (daily_export_limit >= 0),
            plan text NOT NULL DEFAULT 'free'
        )
    """)
    _force_row_security("account_settings")
    # An account reads its settings. Only staff can write them.
    op.execute(f"CREATE POLICY own_read ON core.account_settings FOR SELECT USING ({_ACCOUNT})")
    op.execute(f"CREATE POLICY staff_all ON core.account_settings USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, UPDATE ON core.account_settings TO pl_app")

    op.execute("""
        CREATE TABLE core.saved_views (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            owner_id text NOT NULL,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
            filters jsonb NOT NULL,
            columns jsonb NOT NULL,
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX saved_views_account ON core.saved_views (account_id, name)")
    _force_row_security("saved_views")
    op.execute(f"CREATE POLICY own_rows ON core.saved_views USING ({_ACCOUNT})")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON core.saved_views TO pl_app")

    op.execute("""
        CREATE TABLE core.audit_log (
            id bigint PRIMARY KEY,
            at timestamptz NOT NULL,
            actor_id text NOT NULL,
            staff_role text,
            action text NOT NULL,
            target text NOT NULL,
            before jsonb,
            after jsonb,
            reason text,
            prev_hash bytea NOT NULL,
            hash bytea NOT NULL
        )
    """)
    # pl_app has no right to change rows. The triggers also stop the owner.
    op.execute("""
        CREATE FUNCTION core.refuse_audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON core.audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION core.refuse_audit_change()
    """)
    op.execute("GRANT SELECT, INSERT ON core.audit_log TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.audit_log, core.saved_views, core.account_settings")
    op.execute("DROP FUNCTION core.refuse_audit_change()")
    op.execute("REVOKE USAGE ON SCHEMA core FROM pl_app")
