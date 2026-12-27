"""The bounce reports of the accounts, and one item for each line.

The items have keyed hashes and no addresses. The file is encrypted, and it goes away when the
worker read it.
"""

from alembic import op

revision = "0015"
down_revision = "0013"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _secure(table: str, rights: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    # An account cannot write these rows, because an item gives credits.
    op.execute(f"CREATE POLICY own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})")
    op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.bounce_reports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            user_id text NOT NULL,
            -- A keyed hash. The same file is the same report.
            file_hash bytea NOT NULL,
            kind text NOT NULL,
            file bytea,
            status text NOT NULL DEFAULT 'processing'
                CHECK (status IN ('processing', 'done', 'failed')),
            error_code text,
            created_at timestamptz NOT NULL,
            -- The worker stored the items at this time.
            parsed_at timestamptz,
            finished_at timestamptz,
            -- Why staff must decide.
            hold text CHECK (hold IN ('new_account', 'many_bounces')),
            decision text CHECK (decision IN ('approved', 'refused')),
            decided_by text CHECK (decided_by <> user_id),
            decided_at timestamptz,
            UNIQUE (account_id, file_hash),
            CHECK ((status = 'failed') = (error_code IS NOT NULL)),
            CHECK (status = 'processing' OR file IS NULL),
            CHECK (decision IS NULL OR hold IS NOT NULL),
            CHECK ((decision IS NULL) = (decided_by IS NULL)),
            CHECK ((decision IS NULL) = (decided_at IS NULL))
        )
    """)
    op.execute(
        "CREATE INDEX bounce_reports_open ON core.bounce_reports (account_id)"
        " WHERE status = 'processing'"
    )
    _secure(
        "bounce_reports",
        "SELECT, INSERT, UPDATE (kind, file, status, error_code, parsed_at, finished_at, hold,"
        " decision, decided_by, decided_at)",
    )
    op.execute("""
        CREATE TABLE core.bounce_items (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            report_id uuid NOT NULL REFERENCES core.bounce_reports (id),
            account_id text NOT NULL,
            line integer NOT NULL,
            -- The keyed hash of the address.
            digest bytea,
            -- A hard bounce of an address that the account got. It counts for the status of the
            -- record, also if it gives no credit.
            bounced boolean NOT NULL,
            state text NOT NULL CHECK (state IN ('new', 'accepted', 'refused', 'waiting')),
            reason text,
            -- The record can go away later, so it has no foreign key.
            record_id uuid,
            charge_id bigint REFERENCES core.credit_ledger (id),
            -- The credits that the account paid for the emails of the record.
            credits integer CHECK (credits > 0),
            UNIQUE (report_id, line),
            CHECK ((state = 'new') = (reason IS NULL)),
            CHECK (state = 'refused' OR record_id IS NOT NULL AND charge_id IS NOT NULL
                AND credits IS NOT NULL)
        )
    """)
    # An account gets the credits of a record back one time.
    op.execute(
        "CREATE UNIQUE INDEX bounce_items_one_return ON core.bounce_items (account_id, record_id)"
        " WHERE state = 'accepted'"
    )
    op.execute("CREATE INDEX bounce_items_bounced ON core.bounce_items (digest) WHERE bounced")
    op.execute(
        "CREATE INDEX bounce_items_waiting ON core.bounce_items (report_id) WHERE state = 'waiting'"
    )
    op.execute(
        "CREATE INDEX bounce_items_account ON core.bounce_items (account_id)"
        " WHERE charge_id IS NOT NULL"
    )
    _secure("bounce_items", "SELECT, INSERT, UPDATE (state, reason)")


def downgrade() -> None:
    op.execute("DROP TABLE core.bounce_items, core.bounce_reports")
