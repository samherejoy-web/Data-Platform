"""The suppression lists: the global one, and one for each account.

An entry holds a keyed hash and its kind, and no contact value. Nobody can delete an entry.
`record_sources.hashes` has all hashes of a source that an entry can name. Null means that nobody
calculated them yet. The check then refuses the record, and the worker calculates them.
"""

from alembic import op

revision = "0016"
down_revision = "0015"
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
    # pl_app has no right to delete. The trigger also stops the owner.
    op.execute(f"""
        CREATE TRIGGER no_delete BEFORE DELETE OR TRUNCATE ON core.{table}
        FOR EACH STATEMENT EXECUTE FUNCTION core.refuse_change()
    """)


def upgrade() -> None:
    op.execute("ALTER TABLE core.record_sources ADD COLUMN hashes bytea[]")
    # The records of each hash. With row security, PostgreSQL uses no index for a search in an
    # array, so the hashes need their own rows. The import writes them.
    op.execute("""
        CREATE TABLE core.record_hashes (
            digest bytea NOT NULL,
            record_id uuid NOT NULL,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            PRIMARY KEY (digest, record_id)
        ) PARTITION BY HASH (digest)
    """)
    op.execute("""
        DO $$ BEGIN
            FOR n IN 0..15 LOOP
                EXECUTE format('CREATE TABLE core.%I PARTITION OF core.record_hashes
                    FOR VALUES WITH (MODULUS 16, REMAINDER %s)',
                    'record_hashes_' || lpad(n::text, 2, '0'), n);
            END LOOP;
        END $$
    """)
    op.execute("ALTER TABLE core.record_hashes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.record_hashes FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.record_hashes USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, DELETE ON core.record_hashes TO pl_app")
    op.execute(
        "CREATE INDEX record_sources_no_hashes ON core.record_sources (record_id)"
        " WHERE hashes IS NULL"
    )

    op.execute("""
        CREATE TABLE core.suppressions (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            kind text NOT NULL CHECK (kind IN ('email', 'phone', 'linkedin')),
            digest bytea NOT NULL CHECK (octet_length(digest) = 32),
            source text NOT NULL,
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- A phone number has more entries, for the forms without a country. They follow the
            -- entry with this ID. It has no foreign key, because nobody can delete an entry and the
            -- check of the key takes most of the time of a large file.
            main_id bigint,
            -- Null: the worker must still find the records of this entry for the index.
            matched_at timestamptz,
            -- Null: the entry works.
            reversal_id bigint
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX suppressions_open ON core.suppressions (digest, source, main_id)
        NULLS NOT DISTINCT WHERE reversal_id IS NULL
    """)
    op.execute("CREATE INDEX suppressions_main ON core.suppressions (main_id)")
    op.execute("CREATE INDEX suppressions_new ON core.suppressions (id) WHERE matched_at IS NULL")

    op.execute("""
        CREATE TABLE core.suppression_reversals (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            entry_id bigint NOT NULL REFERENCES core.suppressions (id),
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            status text NOT NULL DEFAULT 'waiting'
                CHECK (status IN ('waiting', 'applied', 'cancelled')),
            requested_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- Null: only a second person can apply the reversal.
            apply_after timestamptz CHECK (apply_after >= created_at + interval '24 hours'),
            decided_by text,
            decided_at timestamptz,
            CHECK ((status = 'waiting') = (decided_by IS NULL)),
            CHECK ((status = 'waiting') = (decided_at IS NULL)),
            CONSTRAINT second_person CHECK (
                status <> 'applied'
                OR decided_by NOT IN (requested_by, 'system:worker')
                OR decided_by = 'system:worker' AND apply_after IS NOT NULL
                    AND decided_at >= apply_after
            )
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX suppression_reversals_waiting
        ON core.suppression_reversals (entry_id) WHERE status = 'waiting'
    """)
    op.execute("""
        ALTER TABLE core.suppressions ADD FOREIGN KEY (reversal_id)
        REFERENCES core.suppression_reversals (id)
    """)
    op.execute("""
        CREATE FUNCTION core.check_reversal() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status <> 'waiting' THEN
                RAISE EXCEPTION 'somebody decided about this reversal before';
            END IF;
            IF NEW.apply_after IS NOT NULL
                AND NEW.apply_after IS DISTINCT FROM OLD.apply_after THEN
                RAISE EXCEPTION 'a delay can only stop';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER check_reversal BEFORE UPDATE ON core.suppression_reversals
        FOR EACH ROW EXECUTE FUNCTION core.check_reversal()
    """)
    op.execute("""
        CREATE FUNCTION core.check_entry() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.reversal_id IS NOT DISTINCT FROM OLD.reversal_id
                OR TG_OP = 'INSERT' AND NEW.reversal_id IS NULL THEN
                RETURN NEW;
            END IF;
            IF TG_OP = 'INSERT' OR OLD.reversal_id IS NOT NULL OR NOT EXISTS (
                SELECT FROM core.suppression_reversals r WHERE r.id = NEW.reversal_id
                AND r.entry_id = coalesce(NEW.main_id, NEW.id) AND r.status = 'applied'
            ) THEN
                RAISE EXCEPTION 'an entry ends only with its applied reversal';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER check_entry BEFORE INSERT OR UPDATE ON core.suppressions
        FOR EACH ROW EXECUTE FUNCTION core.check_entry()
    """)

    op.execute("""
        CREATE TABLE core.account_suppressions (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            account_id text NOT NULL,
            kind text NOT NULL CHECK (kind IN ('email', 'phone', 'domain')),
            digest bytea NOT NULL CHECK (octet_length(digest) = 32),
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            main_id bigint,
            matched_at timestamptz,
            -- Null: the entry works.
            removed_at timestamptz,
            removed_by text,
            CHECK ((removed_at IS NULL) = (removed_by IS NULL))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX account_suppressions_open
        ON core.account_suppressions (digest, account_id, main_id)
        NULLS NOT DISTINCT WHERE removed_at IS NULL
    """)
    op.execute("CREATE INDEX account_suppressions_main ON core.account_suppressions (main_id)")
    op.execute(
        "CREATE INDEX account_suppressions_list ON core.account_suppressions (account_id, id)"
    )
    op.execute(
        "CREATE INDEX account_suppressions_new ON core.account_suppressions (id)"
        " WHERE matched_at IS NULL"
    )
    _secure(
        "suppressions",
        "SELECT, INSERT, UPDATE (matched_at, reversal_id)",
        f"staff_all ON core.suppressions USING ({_STAFF})",
    )
    _secure(
        "suppression_reversals",
        "SELECT, INSERT, UPDATE (status, apply_after, decided_by, decided_at)",
        f"staff_all ON core.suppression_reversals USING ({_STAFF})",
    )
    _secure(
        "account_suppressions",
        "SELECT, INSERT, UPDATE (matched_at, removed_at, removed_by)",
        f"own_rows ON core.account_suppressions USING ({_ACCOUNT})",
        f"staff_all ON core.account_suppressions USING ({_STAFF})",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE core.suppressions DROP CONSTRAINT suppressions_reversal_id_fkey")
    op.execute(
        "DROP TABLE core.account_suppressions, core.suppression_reversals, core.suppressions"
    )
    op.execute("DROP FUNCTION core.check_entry(), core.check_reversal()")
    op.execute("DROP TABLE core.record_hashes")
    op.execute("ALTER TABLE core.record_sources DROP COLUMN hashes")
