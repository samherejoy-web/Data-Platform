"""Exports, their rows and their receipts.

A delivered row is encrypted. It goes away with the file, and the counts stay for the receipt.
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _secure_account(table: str, rights: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})")
    op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.exports (
            id uuid PRIMARY KEY,
            account_id text NOT NULL,
            user_id text NOT NULL,
            key text NOT NULL,
            request_hash bytea NOT NULL,
            -- open: the worker delivers groups. closing: no more deliveries, the worker makes the
            -- file. done: the file and the receipt are ready.
            status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closing', 'done')),
            outcome text CHECK (outcome IN ('complete', 'cancelled', 'stopped')),
            -- The code of the fault that stopped the export.
            fault text,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            format text NOT NULL CHECK (format IN ('csv', 'xlsx', 'json')),
            columns jsonb NOT NULL,
            -- The filters of the search. They can hold names, so they are encrypted. Null: the
            -- request had IDs.
            filters bytea,
            allow_unknown boolean NOT NULL,
            total integer NOT NULL CHECK (total > 0),
            -- The versions and the plan that the user confirmed.
            rate_version_id bigint NOT NULL REFERENCES core.rate_versions (id),
            plan_version_id bigint NOT NULL REFERENCES core.plan_versions (id),
            plan text NOT NULL,
            most_credits integer NOT NULL CHECK (most_credits >= 0),
            hold_id uuid REFERENCES core.credit_holds (id),
            -- The worker does nothing before this time.
            wake_at timestamptz,
            created_at timestamptz NOT NULL,
            finished_at timestamptz,
            -- Null after the file went away.
            file_key text,
            receipt jsonb,
            UNIQUE (account_id, key),
            CHECK ((status = 'open') = (outcome IS NULL)),
            CHECK ((status = 'done') = (receipt IS NOT NULL)),
            CHECK ((status = 'done') = (finished_at IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX exports_account ON core.exports (account_id, created_at DESC, id)")
    op.execute("CREATE INDEX exports_work ON core.exports (wake_at) WHERE status <> 'done'")
    op.execute(
        "CREATE INDEX exports_files ON core.exports (finished_at) WHERE file_key IS NOT NULL"
    )
    _secure_account(
        "exports",
        "SELECT, INSERT, UPDATE (status, outcome, fault, wake_at, finished_at, file_key, receipt)",
    )
    # A receipt never changes, and an export that ended does not start again.
    op.execute("""
        CREATE FUNCTION core.keep_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'done' AND (NEW.status, NEW.outcome, NEW.receipt, NEW.finished_at)
                IS DISTINCT FROM (OLD.status, OLD.outcome, OLD.receipt, OLD.finished_at) THEN
                RAISE EXCEPTION 'a receipt never changes';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(
        "CREATE TRIGGER keep_receipt BEFORE UPDATE ON core.exports"
        " FOR EACH ROW EXECUTE FUNCTION core.keep_receipt()"
    )

    op.execute("""
        CREATE TABLE core.export_rows (
            export_id uuid NOT NULL REFERENCES core.exports (id),
            account_id text NOT NULL,
            position integer NOT NULL,
            record_id uuid NOT NULL,
            -- waiting, delivered, or why the record is not in the file.
            state text NOT NULL DEFAULT 'waiting' CHECK (state ~ '^[a-z_]{1,40}$'),
            -- The email check of this record is not ready before this time.
            retry_at timestamptz,
            -- For a delivered row: the record that it gave, its price, the hash of the values and
            -- the encrypted values.
            root_id uuid,
            credits integer NOT NULL DEFAULT 0 CHECK (credits >= 0),
            -- The charge of these credits, for their return.
            charge_id bigint REFERENCES core.credit_ledger (id),
            content_hash bytea,
            content bytea,
            PRIMARY KEY (export_id, position),
            CHECK ((state = 'delivered') = (root_id IS NOT NULL)),
            CHECK ((state = 'delivered') = (content_hash IS NOT NULL)),
            CHECK (state = 'delivered' OR credits = 0),
            CHECK (credits = 0 OR charge_id IS NOT NULL)
        )
    """)
    # The database refuses a second delivery of one record in one export.
    op.execute(
        "CREATE UNIQUE INDEX export_rows_root ON core.export_rows (export_id, root_id)"
        " WHERE root_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX export_rows_waiting ON core.export_rows (export_id, position)"
        " WHERE state = 'waiting'"
    )
    _secure_account(
        "export_rows",
        "SELECT, INSERT, UPDATE (state, retry_at, root_id, credits, charge_id, content_hash,"
        " content)",
    )


def downgrade() -> None:
    op.execute("DROP TABLE core.export_rows, core.exports")
    op.execute("DROP FUNCTION core.keep_receipt()")
