"""What each account paid for, and the answers of the reveals.

These tables hold keyed hashes and no contact values.
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _secure_account(table: str, rights: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    # An account cannot write these rows, because a delivery makes a record free.
    op.execute(f"CREATE POLICY own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})")
    op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def upgrade() -> None:
    # One row for each account and record. The record can go away later, so it has no foreign key.
    op.execute("""
        CREATE TABLE core.deliveries (
            account_id text NOT NULL,
            record_id uuid NOT NULL,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            -- Each payment adds one item: kind (email, phone, company), fields, digests, credits,
            -- charge (the ledger row), user, at. No item goes away.
            paid jsonb NOT NULL CHECK (jsonb_typeof(paid) = 'array'),
            first_at timestamptz NOT NULL,
            last_at timestamptz NOT NULL,
            PRIMARY KEY (account_id, record_id)
        )
    """)
    _secure_account("deliveries", "SELECT, INSERT, UPDATE (paid, last_at)")

    op.execute("""
        CREATE TABLE core.reveals (
            account_id text NOT NULL,
            key text NOT NULL,
            user_id text NOT NULL,
            request_hash bytea NOT NULL,
            -- Null: the reveal was free.
            charge_id bigint REFERENCES core.credit_ledger (id),
            charged integer NOT NULL CHECK (charged >= 0),
            balance bigint NOT NULL,
            -- The answer, with the hash of each value in place of the value.
            rows jsonb NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (account_id, key),
            CHECK ((charged = 0) = (charge_id IS NULL))
        )
    """)
    _secure_account("reveals", "SELECT, INSERT")


def downgrade() -> None:
    op.execute("DROP TABLE core.reveals, core.deliveries")
