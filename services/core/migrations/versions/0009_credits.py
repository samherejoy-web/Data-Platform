"""The credit ledger, lots, holds, member limits, staff credit changes and plan versions.

The ledger is the truth. Its trigger calculates the balance after each row, and a check refuses a
balance below zero. All writers of one account take the same lock, so the last row is correct.
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _secure(table: str, rights: str, *policies: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    for policy in policies:
        op.execute(f"CREATE POLICY {policy}")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def _secure_account(table: str, rights: str) -> None:
    _secure(
        table,
        rights,
        f"own_rows ON core.{table} USING ({_ACCOUNT})",
        f"staff_all ON core.{table} USING ({_STAFF})",
    )


def _append_only(table: str, events: str) -> None:
    # pl_app has no right to change rows. The trigger also stops the owner.
    op.execute(f"""
        CREATE TRIGGER append_only BEFORE {events} ON core.{table}
        FOR EACH STATEMENT EXECUTE FUNCTION core.refuse_change()
    """)


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION core.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END
        $$
    """)

    op.execute("""
        CREATE TABLE core.credit_holds (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            user_id text NOT NULL,
            credits integer NOT NULL CHECK (credits > 0),
            -- The credits that charges took from this hold.
            used integer NOT NULL DEFAULT 0 CHECK (used BETWEEN 0 AND credits),
            key text NOT NULL,
            request_hash bytea NOT NULL,
            created_at timestamptz NOT NULL,
            released_at timestamptz,
            UNIQUE (account_id, key)
        )
    """)
    op.execute(
        "CREATE INDEX credit_holds_open ON core.credit_holds (account_id) WHERE released_at IS NULL"
    )
    _secure_account("credit_holds", "SELECT, INSERT, UPDATE (used, released_at)")

    op.execute("""
        CREATE TABLE core.credit_ledger (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            account_id text NOT NULL,
            kind text NOT NULL
                CHECK (kind IN ('grant', 'charge', 'give_back', 'expire', 'adjust')),
            source text CHECK (source IN ('free', 'plan', 'pack', 'staff')),
            credits integer NOT NULL,
            -- The trigger sets this value.
            balance_after bigint NOT NULL
                CONSTRAINT balance_not_negative CHECK (balance_after >= 0),
            -- An expire row has no key, because no request made it.
            key text,
            request_hash bytea,
            user_id text,
            hold_id uuid REFERENCES core.credit_holds (id),
            -- The charge that a give_back row returns.
            charge_id bigint REFERENCES core.credit_ledger (id),
            -- The lot that an expire row ends.
            lot_id bigint REFERENCES core.credit_ledger (id),
            -- The end of the new lot. For a charge, the last end of the lots that it used.
            ends_at timestamptz,
            created_at timestamptz NOT NULL,
            UNIQUE (account_id, kind, key),
            CHECK (CASE WHEN kind IN ('grant', 'give_back') THEN credits > 0 ELSE credits < 0 END),
            CHECK ((kind IN ('grant', 'adjust')) = (source IS NOT NULL)),
            CHECK ((kind = 'charge') = (user_id IS NOT NULL)),
            CHECK (kind = 'charge' OR hold_id IS NULL),
            CHECK ((kind = 'give_back') = (charge_id IS NOT NULL)),
            CHECK ((kind = 'expire') = (lot_id IS NOT NULL)),
            CHECK ((kind = 'expire') = (key IS NULL)),
            CHECK ((key IS NULL) = (request_hash IS NULL))
        )
    """)
    op.execute("CREATE INDEX credit_ledger_account ON core.credit_ledger (account_id, id DESC)")
    op.execute(
        "CREATE INDEX credit_ledger_returns ON core.credit_ledger (charge_id)"
        " WHERE charge_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX credit_ledger_member ON core.credit_ledger (account_id, user_id, created_at)"
        " WHERE kind = 'charge'"
    )
    # The function runs with the rights of the writer. A writer that can add a row can also read
    # the rows of that account, so row security hides nothing here.
    op.execute("""
        CREATE FUNCTION core.add_to_ledger() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            charged bigint;
            returned bigint;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtext('credits'), hashtext(NEW.account_id));
            -- A new ID after the wait. So the order of the IDs is the order of the changes.
            NEW.id := nextval(pg_get_serial_sequence('core.credit_ledger', 'id'));
            NEW.balance_after := NEW.credits + coalesce((
                SELECT balance_after FROM core.credit_ledger
                WHERE account_id = NEW.account_id ORDER BY id DESC LIMIT 1), 0);
            IF NEW.kind = 'give_back' THEN
                SELECT -credits INTO charged FROM core.credit_ledger
                WHERE id = NEW.charge_id AND account_id = NEW.account_id AND kind = 'charge';
                SELECT coalesce(sum(credits), 0) INTO returned FROM core.credit_ledger
                WHERE charge_id = NEW.charge_id;
                IF charged IS NULL OR returned + NEW.credits > charged THEN
                    RAISE EXCEPTION 'the return is more than the charge';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER add_to_ledger BEFORE INSERT ON core.credit_ledger
        FOR EACH ROW EXECUTE FUNCTION core.add_to_ledger()
    """)
    _append_only("credit_ledger", "UPDATE OR DELETE OR TRUNCATE")
    _secure_account("credit_ledger", "SELECT, INSERT")
    op.execute("GRANT USAGE ON SEQUENCE core.credit_ledger_id_seq TO pl_app")

    # What is left of each grant or give_back row.
    op.execute("""
        CREATE TABLE core.credit_lots (
            id bigint PRIMARY KEY REFERENCES core.credit_ledger (id),
            account_id text NOT NULL,
            credits integer NOT NULL CHECK (credits > 0),
            remaining integer NOT NULL CHECK (remaining BETWEEN 0 AND credits),
            ends_at timestamptz
        )
    """)
    op.execute(
        "CREATE INDEX credit_lots_open ON core.credit_lots (account_id, ends_at)"
        " WHERE remaining > 0"
    )
    _secure_account("credit_lots", "SELECT, INSERT, UPDATE (remaining)")

    # A row with null credits has no limit.
    op.execute("""
        CREATE TABLE core.credit_limits (
            account_id text NOT NULL,
            user_id text NOT NULL,
            credits integer CHECK (credits >= 0),
            updated_by text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (account_id, user_id)
        )
    """)
    _secure_account("credit_limits", "SELECT, INSERT, UPDATE")

    op.execute("""
        CREATE TABLE core.credit_changes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            credits integer NOT NULL CHECK (credits <> 0),
            ends_at timestamptz,
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            key text NOT NULL,
            request_hash bytea NOT NULL,
            status text NOT NULL DEFAULT 'waiting'
                CHECK (status IN ('waiting', 'applied', 'cancelled', 'failed')),
            requested_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- Null: only a second person can apply the change.
            apply_after timestamptz CHECK (apply_after >= created_at + interval '24 hours'),
            decided_by text,
            decided_at timestamptz,
            ledger_id bigint REFERENCES core.credit_ledger (id),
            UNIQUE (account_id, key),
            CHECK ((status = 'waiting') = (decided_by IS NULL)),
            CHECK ((status = 'waiting') = (decided_at IS NULL)),
            CHECK ((status = 'applied') = (ledger_id IS NOT NULL)),
            CONSTRAINT second_person CHECK (
                status <> 'applied' OR credits BETWEEN -10000 AND 10000
                OR decided_by <> requested_by AND decided_by <> 'system:worker'
                OR decided_by = 'system:worker' AND decided_at >= apply_after
                    AND apply_after IS NOT NULL
            )
        )
    """)
    op.execute("CREATE INDEX credit_changes_new ON core.credit_changes (created_at DESC, id)")
    op.execute(
        "CREATE INDEX credit_changes_waiting ON core.credit_changes (apply_after)"
        " WHERE status = 'waiting'"
    )
    # A customer does not see the reason of the staff.
    _secure(
        "credit_changes",
        "SELECT, INSERT, UPDATE (status, decided_by, decided_at, ledger_id)",
        f"staff_all ON core.credit_changes USING ({_STAFF})",
    )

    op.execute("""
        CREATE TABLE core.plan_versions (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            starts_at timestamptz NOT NULL DEFAULT now(),
            catalog jsonb NOT NULL,
            created_by text NOT NULL,
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (starts_at >= created_at)
        )
    """)
    op.execute("CREATE INDEX plan_versions_start ON core.plan_versions (starts_at DESC, id DESC)")
    # Prices are in paisa and cents. Add the row before row security, which applies to the owner.
    op.execute("""
        INSERT INTO core.plan_versions (catalog, created_by, reason) VALUES (
            '{
                "plans": [
                    {"key": "free", "name": "Free", "monthly_credits": 0, "for_sale": true,
                     "month": {"inr": 0, "usd": 0}, "year": {"inr": 0, "usd": 0}},
                    {"key": "starter", "name": "Starter", "monthly_credits": 1000,
                     "for_sale": true,
                     "month": {"inr": 249900, "usd": 2900}, "year": {"inr": 2499000, "usd": 29000}},
                    {"key": "growth", "name": "Growth", "monthly_credits": 5000,
                     "for_sale": true,
                     "month": {"inr": 799900, "usd": 9900}, "year": {"inr": 7999000, "usd": 99000}}
                ],
                "packs": [
                    {"key": "pack_1000", "name": "1,000 credits", "credits": 1000,
                     "price": {"inr": 299900, "usd": 3900}},
                    {"key": "pack_5000", "name": "5,000 credits", "credits": 5000,
                     "price": {"inr": 1199900, "usd": 14900}}
                ]
            }',
            'system',
            'TEST VALUES: do not launch with these credits and prices'
        )
    """)
    _secure(
        "plan_versions",
        "SELECT, INSERT, DELETE",
        "read_all ON core.plan_versions FOR SELECT USING (true)",
        f"staff_all ON core.plan_versions USING ({_STAFF})",
    )
    _append_only("plan_versions", "UPDATE OR TRUNCATE")
    op.execute("""
        CREATE FUNCTION core.refuse_started_plan_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.starts_at <= clock_timestamp() THEN
                RAISE EXCEPTION 'this plan version has started';
            END IF;
            RETURN OLD;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER keep_started BEFORE DELETE ON core.plan_versions
        FOR EACH ROW EXECUTE FUNCTION core.refuse_started_plan_delete()
    """)


def downgrade() -> None:
    op.execute(
        "DROP TABLE core.plan_versions, core.credit_changes, core.credit_limits,"
        " core.credit_lots, core.credit_ledger, core.credit_holds"
    )
    op.execute(
        "DROP FUNCTION core.refuse_started_plan_delete(), core.add_to_ledger(),"
        " core.refuse_change()"
    )
