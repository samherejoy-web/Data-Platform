"""The credit ledger, lots, holds, member limits, staff credit changes and plan versions.

The ledger is the truth. Its triggers calculate the balance after each row and change the lots and
the holds, so pl_app cannot write these values. All writers of one account take the same lock.
An account session can add only charges, expire rows, holds and the one free grant. The limits of
the members are an exception: the database does not know the owner of an account, so the route
checks that role.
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


def _trigger(function: str, table: str, when: str) -> None:
    op.execute(f"""
        CREATE TRIGGER {function} {when} ON core.{table}
        FOR EACH ROW EXECUTE FUNCTION core.{function}()
    """)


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

    # The lock stays until the transaction ends, but the short time limit applies only here.
    op.execute("""
        CREATE FUNCTION core.wait_for_lock(name text, key text) RETURNS void
        LANGUAGE plpgsql SET lock_timeout = '5s' AS $$
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtext(name), pg_catalog.hashtext(key));
        END
        $$
    """)
    # The value of the free plan replaces the general value of the rate card.
    op.execute("""
        CREATE FUNCTION core.free_credits() RETURNS integer LANGUAGE sql STABLE AS $$
            SELECT coalesce(card #>> '{plans,free,free_plan_credits}',
                card ->> 'free_plan_credits', '0')::integer
            FROM core.rate_versions WHERE starts_at <= now()
            ORDER BY starts_at DESC, id DESC LIMIT 1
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
    # Only the trigger of the ledger changes `used`.
    _secure_account(
        "credit_holds",
        "SELECT, INSERT (account_id, user_id, credits, key, request_hash, created_at),"
        " UPDATE (released_at)",
    )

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
            -- The lot that an expire row ends, or that an adjust row takes from. A refund of a
            -- payment takes only from the lots of that payment.
            lot_id bigint REFERENCES core.credit_ledger (id),
            -- The end of the new lot. For a charge, the first end of the lots that it used.
            ends_at timestamptz,
            created_at timestamptz NOT NULL,
            UNIQUE (account_id, kind, key),
            -- A free grant of 0 records that the account had its turn.
            CHECK (CASE WHEN kind = 'grant' AND key = 'free' THEN credits >= 0
                WHEN kind IN ('grant', 'give_back') THEN credits > 0 ELSE credits < 0 END),
            CHECK (kind <> 'grant' OR (source = 'free') = (key = 'free')),
            CHECK ((kind IN ('grant', 'adjust')) = (source IS NOT NULL)),
            CHECK ((kind = 'charge') = (user_id IS NOT NULL)),
            CHECK (kind = 'charge' OR hold_id IS NULL),
            CHECK ((kind = 'give_back') = (charge_id IS NOT NULL)),
            CHECK (CASE kind WHEN 'expire' THEN lot_id IS NOT NULL
                WHEN 'adjust' THEN true ELSE lot_id IS NULL END),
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
    _append_only("credit_ledger", "UPDATE OR DELETE OR TRUNCATE")
    _secure(
        "credit_ledger",
        "SELECT, INSERT",
        f"own_read ON core.credit_ledger FOR SELECT USING ({_ACCOUNT})",
        f"own_add ON core.credit_ledger FOR INSERT WITH CHECK ({_ACCOUNT}"
        " AND (kind IN ('charge', 'expire') OR kind = 'grant' AND key = 'free'))",
        f"staff_all ON core.credit_ledger USING ({_STAFF})",
    )

    # What is left of each grant or give_back row. pl_app only reads it.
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
    _secure_account("credit_lots", "SELECT")

    # These two functions run with the rights of the owner, so that they can write the lots. The
    # policies apply to the owner too, and they use the settings of the session.
    op.execute("""
        CREATE FUNCTION core.add_to_ledger() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            v_charged bigint;
            v_returned bigint;
            v_since timestamptz := NEW.created_at;
            v_taken bigint;
        BEGIN
            IF nullif(current_setting('app.staff', true), '') IS NULL
                AND nullif(current_setting('app.account_id', true), '')
                    IS DISTINCT FROM NEW.account_id THEN
                RAISE EXCEPTION 'no right to change the credits of this account'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            PERFORM core.wait_for_lock('credits', NEW.account_id);
            -- A new ID after the wait. So the order of the IDs is the order of the changes.
            NEW.id := nextval('core.credit_ledger_id_seq');
            IF NEW.kind = 'grant' AND NEW.key = 'free' THEN
                NEW.credits := core.free_credits();
            END IF;
            NEW.balance_after := NEW.credits + coalesce((
                SELECT l.balance_after FROM core.credit_ledger l
                WHERE l.account_id = NEW.account_id ORDER BY l.id DESC LIMIT 1), 0);
            IF NEW.balance_after < 0 THEN
                RETURN NEW;  -- The check of the table refuses it.
            END IF;
            IF NEW.kind = 'give_back' THEN
                SELECT -l.credits INTO v_charged FROM core.credit_ledger l
                WHERE l.id = NEW.charge_id AND l.account_id = NEW.account_id
                    AND l.kind = 'charge';
                SELECT coalesce(sum(l.credits), 0) INTO v_returned FROM core.credit_ledger l
                WHERE l.charge_id = NEW.charge_id;
                IF v_charged IS NULL OR v_returned + NEW.credits > v_charged THEN
                    RAISE EXCEPTION 'the return is more than the charge';
                END IF;
            ELSIF NEW.kind = 'expire' THEN
                UPDATE core.credit_lots l SET remaining = l.remaining + NEW.credits
                WHERE l.id = NEW.lot_id AND l.account_id = NEW.account_id
                    AND l.ends_at <= NEW.created_at AND l.remaining >= -NEW.credits;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'this lot has not ended, or it has less credits';
                END IF;
            ELSIF NEW.kind = 'adjust' AND NEW.lot_id IS NOT NULL THEN
                UPDATE core.credit_lots l SET remaining = l.remaining + NEW.credits
                WHERE l.id = NEW.lot_id AND l.account_id = NEW.account_id
                    AND l.remaining >= -NEW.credits
                RETURNING l.ends_at INTO NEW.ends_at;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'this lot has less credits';
                END IF;
            ELSIF NEW.kind IN ('charge', 'adjust') THEN
                IF NEW.hold_id IS NOT NULL THEN
                    UPDATE core.credit_holds h SET used = h.used - NEW.credits
                    WHERE h.id = NEW.hold_id AND h.account_id = NEW.account_id
                        AND h.user_id = NEW.user_id AND h.released_at IS NULL
                        AND h.used - NEW.credits <= h.credits
                    RETURNING h.created_at INTO v_since;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'this hold does not permit the charge';
                    END IF;
                END IF;
                -- The earliest end first. A lot that ended before the hold does not count.
                WITH usable AS (
                    SELECT l.id, l.remaining, coalesce(sum(l.remaining) OVER (
                        ORDER BY l.ends_at NULLS LAST, l.id
                        ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS earlier
                    FROM core.credit_lots l
                    WHERE l.account_id = NEW.account_id AND l.remaining > 0
                        AND (l.ends_at IS NULL OR l.ends_at > v_since)
                ), used AS (
                    UPDATE core.credit_lots l
                    SET remaining = l.remaining - least(u.remaining, -NEW.credits - u.earlier)
                    FROM usable u WHERE l.id = u.id AND u.earlier < -NEW.credits
                    RETURNING u.remaining - l.remaining AS taken, l.ends_at
                )
                SELECT sum(used.taken), min(used.ends_at) INTO v_taken, NEW.ends_at FROM used;
                IF v_taken IS DISTINCT FROM -NEW.credits THEN
                    RAISE EXCEPTION 'the lots do not have these credits';
                END IF;
            END IF;
            IF NEW.credits < 0 AND NEW.balance_after < (
                SELECT coalesce(sum(h.credits - h.used), 0) FROM core.credit_holds h
                WHERE h.account_id = NEW.account_id AND h.released_at IS NULL) THEN
                RAISE EXCEPTION 'these credits are held';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION core.add_lot() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            INSERT INTO core.credit_lots (id, account_id, credits, remaining, ends_at)
            VALUES (NEW.id, NEW.account_id, NEW.credits, NEW.credits, NEW.ends_at);
            RETURN NULL;
        END
        $$
    """)
    # Without this, pl_app could use the functions for a table of its own.
    op.execute("REVOKE ALL ON FUNCTION core.add_to_ledger(), core.add_lot() FROM PUBLIC")
    _trigger("add_to_ledger", "credit_ledger", "BEFORE INSERT")
    op.execute("""
        CREATE TRIGGER add_lot AFTER INSERT ON core.credit_ledger FOR EACH ROW
        WHEN (NEW.kind IN ('grant', 'give_back') AND NEW.credits > 0)
        EXECUTE FUNCTION core.add_lot()
    """)
    op.execute("""
        CREATE FUNCTION core.check_hold() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF OLD.released_at IS NOT NULL THEN
                    RAISE EXCEPTION 'this hold is closed';
                END IF;
                RETURN NEW;
            END IF;
            PERFORM core.wait_for_lock('credits', NEW.account_id);
            IF NEW.credits + (
                SELECT coalesce(sum(credits - used), 0) FROM core.credit_holds
                WHERE account_id = NEW.account_id AND released_at IS NULL
            ) > coalesce((
                SELECT balance_after FROM core.credit_ledger
                WHERE account_id = NEW.account_id ORDER BY id DESC LIMIT 1), 0) THEN
                RAISE EXCEPTION 'there are not enough credits for this hold';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    _trigger("check_hold", "credit_holds", "BEFORE INSERT OR UPDATE")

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
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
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
            -- One person can decide up to 10,000 credits. The trigger also adds up the changes
            -- of the last 24 hours.
            CONSTRAINT second_person CHECK (
                status <> 'applied'
                OR decided_by = requested_by AND credits BETWEEN -10000 AND 10000
                OR decided_by NOT IN (requested_by, 'system:worker')
                OR decided_by = 'system:worker' AND apply_after IS NOT NULL
                    AND decided_at >= apply_after
            )
        )
    """)
    op.execute(
        "CREATE INDEX credit_changes_alone ON core.credit_changes (decided_at)"
        " WHERE status = 'applied' AND decided_by = requested_by"
    )
    op.execute(
        "CREATE INDEX credit_changes_waiting ON core.credit_changes (apply_after)"
        " WHERE status = 'waiting'"
    )
    # A customer does not see the reason of the staff.
    _secure(
        "credit_changes",
        "SELECT, INSERT, UPDATE (status, apply_after, decided_by, decided_at, ledger_id)",
        f"staff_all ON core.credit_changes USING ({_STAFF})",
    )
    # The larger one of two sums: the credits that one person decided alone in the last 24 hours
    # for this account, and the credits that this person decided alone for all accounts.
    op.execute("""
        CREATE FUNCTION core.decided_alone(account text, person text) RETURNS bigint
        LANGUAGE sql VOLATILE AS $$
            SELECT coalesce(greatest(
                sum(abs(credits)) FILTER (WHERE account_id = account),
                sum(abs(credits)) FILTER (WHERE requested_by = person)), 0)
            FROM core.credit_changes
            WHERE status = 'applied' AND decided_by = requested_by
                AND decided_at > clock_timestamp() - interval '24 hours'
        $$
    """)
    op.execute("""
        CREATE FUNCTION core.check_credit_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF OLD.status <> 'waiting' THEN
                    RAISE EXCEPTION 'somebody decided about this change before';
                END IF;
                IF NEW.apply_after IS NOT NULL
                    AND NEW.apply_after IS DISTINCT FROM OLD.apply_after THEN
                    RAISE EXCEPTION 'a delay can only stop';
                END IF;
            END IF;
            IF NEW.status = 'applied' AND NEW.decided_by = NEW.requested_by THEN
                -- The same order as in the code: the account, then the person.
                PERFORM core.wait_for_lock('credits', NEW.account_id);
                PERFORM core.wait_for_lock('credit_staff', NEW.requested_by);
                NEW.decided_at := clock_timestamp();
                IF abs(NEW.credits) + core.decided_alone(NEW.account_id, NEW.requested_by)
                    > 10000 THEN
                    RAISE EXCEPTION 'second_person: more than 10000 credits in 24 hours';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    _trigger("check_credit_change", "credit_changes", "BEFORE INSERT OR UPDATE")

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
        "DROP FUNCTION core.refuse_started_plan_delete(), core.check_credit_change(),"
        " core.decided_alone(text, text), core.check_hold(), core.add_lot(),"
        " core.add_to_ledger(), core.free_credits(), core.wait_for_lock(text, text),"
        " core.refuse_change()"
    )
