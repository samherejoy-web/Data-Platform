"""The signals of the companies, and the sources that give them."""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.company_signals (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            company_id uuid NOT NULL,
            kind text NOT NULL,
            happened_on date NOT NULL,
            source text NOT NULL,
            detail jsonb NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now(),
            removed_at timestamptz,
            removed_by text,
            CHECK ((removed_at IS NULL) = (removed_by IS NULL)),
            -- A removed signal keeps its place, so the source cannot give it again.
            UNIQUE (company_id, kind, happened_on, source)
        )
    """)
    op.execute("""
        CREATE TABLE core.signal_sources (
            key text PRIMARY KEY,
            enabled boolean NOT NULL DEFAULT false,
            daily_budget integer NOT NULL DEFAULT 1000 CHECK (daily_budget BETWEEN 0 AND 1000000),
            used integer NOT NULL DEFAULT 0,
            used_on date,
            read_until date,
            last_run_at timestamptz,
            last_fault text
        )
    """)
    for table in ("company_signals", "signal_sources"):
        op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
        # FORCE applies the policies to the table owner too.
        op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON core.company_signals TO pl_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON core.signal_sources TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.signal_sources, core.company_signals")
