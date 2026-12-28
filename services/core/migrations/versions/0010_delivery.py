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
            -- Each payment adds one item, and no item goes away:
            -- kind: email, phone, company, or record (a person without contact fields).
            -- covers: the hashes that the payment makes free. delivered: the hashes that the
            -- account got at this time for the first time. The two lists can be different.
            -- credits: the price. charge: the ledger row that paid. worth: the credits of that
            -- payment. fields, user, at.
            -- A covered address that goes out later adds an item with a price of 0, an empty
            -- `covers`, and the charge and worth of the first payment.
            paid jsonb NOT NULL CHECK (jsonb_typeof(paid) = 'array'),
            first_at timestamptz NOT NULL,
            last_at timestamptz NOT NULL,
            -- The last time that this record counted for the limits. Null: it is only the
            -- company of a person.
            counted_at timestamptz,
            PRIMARY KEY (account_id, record_id)
        )
    """)
    op.execute("CREATE INDEX deliveries_counted ON core.deliveries (account_id, counted_at)")
    _secure_account("deliveries", "SELECT, INSERT, UPDATE (paid, last_at, counted_at)")

    # The new companies of each request with more than one group, because their price rounds up
    # one time for the request.
    op.execute("""
        CREATE TABLE core.delivery_companies (
            account_id text NOT NULL,
            request text NOT NULL,
            company_id uuid NOT NULL,
            PRIMARY KEY (account_id, request, company_id)
        )
    """)
    _secure_account("delivery_companies", "SELECT, INSERT")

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
    op.execute("DROP TABLE core.reveals, core.delivery_companies, core.deliveries")
