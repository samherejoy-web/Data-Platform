"""Uploads, import batches, mapping templates, rejects and the source of each value.

record_sources has one row for each record and batch, with all values of that batch. The visible
record is made from these rows. So an undo removes the rows of one batch and makes the record again.
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def _staff_only(table: str, rights: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.import_batches (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            -- A file with more than one table has one batch for each table and the same upload.
            upload_id uuid NOT NULL,
            filename text NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            table_name text,
            source_name text NOT NULL,
            source_class text NOT NULL,
            source_date date,
            priority integer NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
            status text NOT NULL DEFAULT 'uploading' CHECK (status IN ('uploading', 'profiling',
                'mapping', 'dry_run', 'ready', 'running', 'done', 'failed', 'undoing', 'undone')),
            -- Position, header, fill rate and shapes. Example values are only in `examples`.
            columns jsonb NOT NULL DEFAULT '[]',
            -- Encrypted, because the examples can be contact values.
            examples bytea,
            mapping jsonb NOT NULL DEFAULT '[]',
            mapping_version integer NOT NULL DEFAULT 0,
            dry_version integer,
            dry_counts jsonb,
            counts jsonb,
            checkpoint bigint NOT NULL DEFAULT 0,
            error_code text,
            version integer NOT NULL DEFAULT 1,
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            UNIQUE (upload_id, table_name)
        )
    """)
    op.execute("CREATE INDEX import_batches_new ON core.import_batches (created_at DESC, id)")
    op.execute("""
        CREATE TABLE core.import_parts (
            upload_id uuid NOT NULL,
            number integer NOT NULL CHECK (number >= 1),
            size_bytes integer NOT NULL CHECK (size_bytes > 0),
            PRIMARY KEY (upload_id, number)
        )
    """)
    op.execute("""
        CREATE TABLE core.import_templates (
            fingerprint text PRIMARY KEY,
            mapping jsonb NOT NULL,
            batch_id uuid NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE core.import_rejects (
            batch_id uuid NOT NULL REFERENCES core.import_batches (id),
            row_number bigint NOT NULL,
            kind text NOT NULL CHECK (kind IN ('rejected', 'quarantined')),
            reason text NOT NULL,
            PRIMARY KEY (batch_id, row_number)
        )
    """)
    op.execute("""
        CREATE TABLE core.review_pairs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            left_id uuid NOT NULL,
            right_id uuid NOT NULL,
            reason text NOT NULL,
            batch_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'merged', 'separate')),
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (left_id < right_id),
            UNIQUE (left_id, right_id)
        )
    """)
    op.execute("CREATE INDEX review_pairs_right ON core.review_pairs (right_id)")
    op.execute("""
        CREATE TABLE core.record_sources (
            record_id uuid NOT NULL,
            batch_id uuid NOT NULL,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            source_date date,
            priority integer NOT NULL,
            fields jsonb NOT NULL,
            contacts bytea,
            -- [["email", "HEX"], ...]: the match keys that this batch gave.
            keys jsonb NOT NULL,
            company_id uuid,
            PRIMARY KEY (record_id, batch_id)
        ) PARTITION BY HASH (record_id)
    """)
    op.execute("""
        DO $$ BEGIN
            FOR n IN 0..63 LOOP
                EXECUTE format('CREATE TABLE core.%I PARTITION OF core.record_sources
                    FOR VALUES WITH (MODULUS 64, REMAINDER %s)',
                    'record_sources_' || lpad(n::text, 2, '0'), n);
            END LOOP;
        END $$
    """)
    op.execute(
        "CREATE INDEX record_sources_batch ON core.record_sources (batch_id, entity, record_id)"
    )
    op.execute("CREATE INDEX record_sources_company ON core.record_sources (company_id)")
    # A merge that a batch caused. The undo of that batch separates the two records again.
    op.execute("""
        CREATE TABLE core.record_merges (
            loser_id uuid PRIMARY KEY,
            winner_id uuid NOT NULL,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            -- The two records that a row or a key connects. They can be parts of the two above.
            loser_part uuid NOT NULL,
            winner_part uuid NOT NULL,
            -- The batches that prove the merge. The undo of each one makes the group again.
            batch_id uuid NOT NULL,
            other_batch_id uuid,
            weak boolean NOT NULL,
            CHECK (loser_id <> winner_id)
        )
    """)
    op.execute("CREATE INDEX record_merges_winner ON core.record_merges (winner_id)")
    op.execute("CREATE INDEX record_merges_batch ON core.record_merges (batch_id)")
    op.execute("CREATE INDEX record_merges_other_batch ON core.record_merges (other_batch_id)")
    for table in ("import_parts", "import_rejects", "review_pairs", "record_sources"):
        _staff_only(table, "SELECT, INSERT, UPDATE, DELETE")
    _staff_only("record_merges", "SELECT, INSERT, UPDATE, DELETE")
    for table in ("import_batches", "import_templates"):
        _staff_only(table, "SELECT, INSERT, UPDATE")


def downgrade() -> None:
    op.execute(
        "DROP TABLE core.record_merges, core.record_sources, core.review_pairs,"
        " core.import_rejects, core.import_templates, core.import_parts, core.import_batches"
    )
