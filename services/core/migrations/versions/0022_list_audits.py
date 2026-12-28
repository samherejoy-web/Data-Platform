"""The list audits of the accounts, and their use of the quota.

The file is encrypted. It goes away when the report is ready, and the audit after 7 days. The use of
the quota stays longer, but it has only a keyed hash of the file.
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.list_audits (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            user_id text NOT NULL,
            -- The end of the file name, for example ".csv". The full name can have a person.
            kind text NOT NULL,
            file_hash bytea NOT NULL,
            file bytea,
            status text NOT NULL DEFAULT 'reading'
                CHECK (status IN ('reading', 'mapping', 'running', 'done', 'failed')),
            progress integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            columns jsonb NOT NULL DEFAULT '[]',
            mapping jsonb,
            country text,
            report jsonb,
            error_code text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CHECK ((status = 'failed') = (error_code IS NOT NULL)),
            CHECK ((status = 'done') = (report IS NOT NULL)),
            CHECK ((status IN ('done', 'failed')) = (file IS NULL))
        )
    """)
    op.execute("CREATE INDEX list_audits_account ON core.list_audits (account_id, created_at)")
    op.execute("CREATE INDEX list_audits_age ON core.list_audits (created_at)")
    op.execute("""
        CREATE TABLE core.list_audit_uses (
            -- The audit can go away before this row.
            audit_id uuid PRIMARY KEY,
            account_id text NOT NULL,
            file_hash bytea NOT NULL,
            used_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX list_audit_uses_account ON core.list_audit_uses (account_id)")
    op.execute("CREATE INDEX list_audit_uses_file ON core.list_audit_uses (file_hash)")
    for table in ("list_audits", "list_audit_uses"):
        op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
        # FORCE applies the policies to the table owner too.
        op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})")
        op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (file, status, progress, columns, mapping, country,"
        " report, error_code, finished_at) ON core.list_audits TO pl_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON core.list_audit_uses TO pl_app")
    # The results for the addresses of a list do not stay.
    op.execute("GRANT DELETE ON core.email_checks TO pl_app")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON core.email_checks FROM pl_app")
    op.execute("DROP TABLE core.list_audit_uses, core.list_audits")
