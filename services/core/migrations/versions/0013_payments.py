"""Orders, payments and the events of Stripe and Razorpay.

An order holds the price and the credits that the customer confirmed, and they never change. A
payment is unique for each provider, so an event can come many times. A refund or a dispute can
come before its payment, so its table names no account.
"""

from alembic import op

revision = "0013"
down_revision = "0009"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_PROVIDER = "provider text NOT NULL CHECK (provider IN ('stripe', 'razorpay'))"
_CURRENCY = "currency text NOT NULL CHECK (currency IN ('INR', 'USD'))"


def _secure(table: str, rights: str, *policies: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    for policy in policies:
        op.execute(f"CREATE POLICY {policy}")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.billing_accounts (
            account_id text PRIMARY KEY,
            -- The ID that a provider gets. It says nothing about the account.
            id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            country text NOT NULL CHECK (country IN ('IN', 'US')),
            -- Null until the first payment. After that it never changes.
            currency text CHECK (currency IN ('INR', 'USD')),
            stripe_customer text UNIQUE,
            -- The plan that payments gave last. Staff can give a different one.
            plan text NOT NULL DEFAULT 'free',
            -- The next time that the worker must look at this account.
            settle_at timestamptz
        )
    """)
    op.execute("""
        CREATE FUNCTION core.keep_currency() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.currency IS DISTINCT FROM OLD.currency AND OLD.currency IS NOT NULL THEN
                RAISE EXCEPTION 'the currency of a wallet never changes';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER keep_currency BEFORE UPDATE ON core.billing_accounts
        FOR EACH ROW EXECUTE FUNCTION core.keep_currency()
    """)
    op.execute(
        "CREATE INDEX billing_accounts_due ON core.billing_accounts (settle_at)"
        " WHERE settle_at IS NOT NULL"
    )

    op.execute(f"""
        CREATE TABLE core.payment_orders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL REFERENCES core.billing_accounts (account_id),
            user_id text NOT NULL,
            key text NOT NULL,
            request_hash bytea NOT NULL,
            {_PROVIDER},
            kind text NOT NULL CHECK (kind IN ('plan', 'pack')),
            item text NOT NULL,
            item_name text NOT NULL,
            period text CHECK (period IN ('month', 'year')),
            amount bigint NOT NULL CHECK (amount > 0),
            {_CURRENCY},
            -- For each month of a plan, or for the pack.
            credits integer NOT NULL CHECK (credits >= 0),
            -- The rollover of a plan, or the life of a pack.
            expiry_months integer NOT NULL CHECK (expiry_months >= 0),
            grace_days integer NOT NULL CHECK (grace_days >= 0),
            plan_version_id bigint NOT NULL REFERENCES core.plan_versions (id),
            rate_version_id bigint NOT NULL REFERENCES core.rate_versions (id),
            return_path text NOT NULL,
            created_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            -- The references of the provider. Null until it answers.
            provider_ref text,
            checkout_url text,
            subscription_ref text,
            -- The state of a plan. The worker and the events change it.
            paid_until timestamptz,
            -- The end of the plan: paid_until, with the grace if the plan renews.
            access_until timestamptz,
            cancelled_at timestamptz,
            -- The provider confirmed that it makes no more payments.
            stopped_at timestamptz,
            UNIQUE (account_id, key),
            UNIQUE (provider, provider_ref),
            UNIQUE (provider, subscription_ref),
            CHECK ((kind = 'plan') = (period IS NOT NULL)),
            CHECK ((provider = 'razorpay') = (currency = 'INR'))
        )
    """)
    op.execute(
        "CREATE INDEX payment_orders_stop ON core.payment_orders (cancelled_at)"
        " WHERE cancelled_at IS NOT NULL AND stopped_at IS NULL"
    )

    op.execute(f"""
        CREATE TABLE core.payments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            order_id uuid NOT NULL REFERENCES core.payment_orders (id),
            {_PROVIDER},
            payment_ref text NOT NULL,
            -- The reference of refunds. For a Stripe invoice, it is in payment_links.
            charge_ref text,
            amount bigint NOT NULL CHECK (amount > 0),
            {_CURRENCY},
            paid_at timestamptz NOT NULL,
            period_start timestamptz NOT NULL,
            period_end timestamptz CHECK (period_end > period_start),
            -- The money that went back.
            reversed bigint NOT NULL DEFAULT 0 CHECK (reversed BETWEEN 0 AND amount),
            credits_taken bigint NOT NULL DEFAULT 0 CHECK (credits_taken >= 0),
            UNIQUE (provider, payment_ref)
        )
    """)
    op.execute("CREATE INDEX payments_account ON core.payments (account_id, paid_at DESC)")
    op.execute("CREATE INDEX payments_order ON core.payments (order_id)")
    op.execute("CREATE INDEX payments_charge ON core.payments (provider, charge_ref)")

    op.execute("""
        CREATE TABLE core.payment_lots (
            lot_id bigint PRIMARY KEY REFERENCES core.credit_ledger (id),
            account_id text NOT NULL,
            payment_id uuid NOT NULL REFERENCES core.payments (id),
            -- Null: credits that came back after a dispute that we won.
            month integer CHECK (month BETWEEN 0 AND 11),
            credits integer NOT NULL CHECK (credits > 0),
            UNIQUE (payment_id, month)
        )
    """)
    op.execute("CREATE INDEX payment_lots_account ON core.payment_lots (account_id)")
    # A session of the customer makes orders. Only a staff or worker session makes payments,
    # because a payment gives credits.
    _secure(
        "billing_accounts",
        "SELECT, INSERT, UPDATE",
        f"own_rows ON core.billing_accounts USING ({_ACCOUNT})",
        f"staff_all ON core.billing_accounts USING ({_STAFF})",
    )
    _secure(
        "payment_orders",
        "SELECT, INSERT, UPDATE (provider_ref, checkout_url, subscription_ref, paid_until,"
        " access_until, cancelled_at, stopped_at)",
        f"own_rows ON core.payment_orders USING ({_ACCOUNT})",
        f"staff_all ON core.payment_orders USING ({_STAFF})",
    )
    for table, rights in (
        ("payments", "SELECT, INSERT, UPDATE (reversed, credits_taken)"),
        ("payment_lots", "SELECT, INSERT"),
    ):
        _secure(
            table,
            rights,
            f"own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})",
            f"staff_all ON core.{table} USING ({_STAFF})",
        )

    op.execute(f"""
        CREATE TABLE core.payment_links (
            {_PROVIDER},
            charge_ref text NOT NULL,
            payment_ref text NOT NULL,
            PRIMARY KEY (provider, charge_ref)
        )
    """)
    op.execute("CREATE INDEX payment_links_payment ON core.payment_links (provider, payment_ref)")
    op.execute(f"""
        CREATE TABLE core.payment_reversals (
            {_PROVIDER},
            ref text NOT NULL,
            charge_ref text NOT NULL,
            amount bigint NOT NULL CHECK (amount >= 0),
            currency text NOT NULL,
            active boolean NOT NULL,
            PRIMARY KEY (provider, ref)
        )
    """)
    op.execute(
        "CREATE INDEX payment_reversals_charge ON core.payment_reversals (provider, charge_ref)"
    )
    # An event that is not "done" can come again. No column holds its content.
    op.execute(f"""
        CREATE TABLE core.payment_events (
            {_PROVIDER},
            event_id text NOT NULL,
            type text NOT NULL,
            outcome text NOT NULL CHECK (outcome IN ('done', 'unmatched', 'refused')),
            received_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (provider, event_id)
        )
    """)
    # Razorpay needs a plan object for each price.
    op.execute(f"""
        CREATE TABLE core.provider_plans (
            {_PROVIDER},
            -- The plan belongs to this key of the provider. A live key does not see a test plan.
            provider_key text NOT NULL,
            name text NOT NULL,
            period text NOT NULL,
            amount bigint NOT NULL,
            {_CURRENCY},
            ref text NOT NULL,
            PRIMARY KEY (provider, provider_key, name, period, amount, currency)
        )
    """)
    for table, rights in (
        ("payment_links", "SELECT, INSERT"),
        ("payment_reversals", "SELECT, INSERT, UPDATE (amount, currency, active)"),
        ("payment_events", "SELECT, INSERT, UPDATE (outcome, received_at)"),
        ("provider_plans", "SELECT, INSERT"),
    ):
        _secure(table, rights, f"staff_all ON core.{table} USING ({_STAFF})")


def downgrade() -> None:
    op.execute(
        "DROP TABLE core.provider_plans, core.payment_events, core.payment_reversals,"
        " core.payment_links, core.payment_lots, core.payments, core.payment_orders,"
        " core.billing_accounts"
    )
    op.execute("DROP FUNCTION core.keep_currency()")
