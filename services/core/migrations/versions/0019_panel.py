"""The view as a customer, the restart of a job, and the indexes of the overview."""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.view_sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id text NOT NULL,
            account_id text NOT NULL,
            started_at timestamptz NOT NULL DEFAULT now(),
            ends_at timestamptz NOT NULL DEFAULT now() + interval '30 minutes',
            ended_at timestamptz,
            CHECK (ends_at > started_at AND ends_at <= started_at + interval '30 minutes')
        )
    """)
    # One open view for each person. A view whose time is over also counts, so a start ends it.
    op.execute(
        "CREATE UNIQUE INDEX view_sessions_open ON core.view_sessions (user_id)"
        " WHERE ended_at IS NULL"
    )
    op.execute("ALTER TABLE core.view_sessions ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute("ALTER TABLE core.view_sessions FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.view_sessions USING ({_STAFF})")
    op.execute(
        "GRANT SELECT, INSERT (user_id, account_id), UPDATE (ended_at)"
        " ON core.view_sessions TO pl_app"
    )

    # The job that took the place of a failed job. So a failed job starts again one time only.
    op.execute("ALTER TABLE core.jobs ADD COLUMN restarted_as bigint REFERENCES core.jobs (id)")
    op.execute("CREATE INDEX jobs_failed ON core.jobs (id DESC) WHERE status = 'failed'")
    op.execute(
        "CREATE INDEX credit_ledger_use ON core.credit_ledger (created_at)"
        " INCLUDE (account_id, credits) WHERE kind = 'charge'"
    )
    op.execute("CREATE INDEX payments_time ON core.payments (paid_at)")
    op.execute("CREATE INDEX exports_time ON core.exports (created_at)")


def downgrade() -> None:
    op.execute("DROP INDEX core.exports_time, core.payments_time, core.credit_ledger_use")
    op.execute("DROP INDEX core.jobs_failed")
    op.execute("ALTER TABLE core.jobs DROP COLUMN restarted_as")
    op.execute("DROP TABLE core.view_sessions")
