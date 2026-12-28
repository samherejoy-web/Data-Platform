"""People, companies, their match keys, the company hierarchy and the job queue.

The records are global, so these tables have no account_id. Only a staff session or the worker
reads them. The large tables have 64 hash partitions from the start.
Emails and phone numbers are together in the encrypted column `contacts`.
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_PARTITIONS = 64


def _partitioned(table: str, columns: str, key: str) -> None:
    op.execute(f"CREATE TABLE core.{table} ({columns}) PARTITION BY HASH ({key})")
    # pl_app has no right on a partition, because row security of the parent does not apply there.
    op.execute(f"""
        DO $$ BEGIN
            FOR n IN 0..{_PARTITIONS - 1} LOOP
                EXECUTE format('CREATE TABLE core.%I PARTITION OF core.{table}
                    FOR VALUES WITH (MODULUS {_PARTITIONS}, REMAINDER %s)',
                    '{table}_' || lpad(n::text, 2, '0'), n);
            END LOOP;
        END $$
    """)


def _staff_only(table: str, rights: str) -> None:
    op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(f"GRANT {rights} ON core.{table} TO pl_app")


def _record_columns(prefix: str) -> str:
    return f"""
        id uuid NOT NULL PRIMARY KEY,
        status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'merged', 'removed')),
        merged_into uuid,
        attributes jsonb NOT NULL DEFAULT '{{}}',
        contacts bytea,
        {prefix}source_class text,
        {prefix}source_name text,
        {prefix}import_batch text,
        {prefix}collected_date date,
        {prefix}created_date date NOT NULL DEFAULT CURRENT_DATE,
        {prefix}updated_date date NOT NULL DEFAULT CURRENT_DATE,
        {prefix}data_score bigint,
        changed_at timestamptz NOT NULL DEFAULT now(),
        CHECK ((status = 'merged') = (merged_into IS NOT NULL)),
    """


def upgrade() -> None:
    _partitioned(
        "companies",
        _record_columns("company_")
        + """
        company_name text,
        legal_name text,
        website text,
        domain text,
        company_linkedin_url text,
        founded_year bigint,
        company_city text,
        company_state text,
        company_country text,
        employee_count bigint,
        employee_range text,
        revenue bigint,
        revenue_range text,
        industry text,
        company_type text,
        latest_funding_stage text,
        total_funding bigint,
        parent_company text,
        parent_domain text,
        cin text,
        parent_id uuid,
        ultimate_parent_id uuid,
        relation_type text
            CHECK (relation_type IN ('subsidiary', 'branch', 'brand', 'gcc_unit')),
        relation_source text,
        relation_confidence integer CHECK (relation_confidence BETWEEN 0 AND 100),
        relation_valid_from date,
        relation_valid_to date,
        CHECK (parent_id <> id)
        """,
        "id",
    )
    op.execute("CREATE INDEX companies_parent ON core.companies (parent_id)")
    _partitioned(
        "people",
        _record_columns("")
        + """
        company_id uuid REFERENCES core.companies (id),
        first_name text,
        last_name text,
        full_name text,
        title text,
        normalised_title text,
        seniority text,
        seniority_rank bigint,
        department text,
        job_function text,
        person_linkedin_url text,
        city text,
        state text,
        country text,
        primary_email_status text,
        primary_email_last_checked_date date,
        secondary_email_status text
        """,
        "id",
    )
    op.execute("CREATE INDEX people_company ON core.people (company_id)")
    _partitioned(
        "record_keys",
        """
        kind text NOT NULL,
        digest bytea NOT NULL,
        entity text NOT NULL CHECK (entity IN ('person', 'company')),
        record_id uuid NOT NULL,
        batch_id uuid NOT NULL,
        PRIMARY KEY (digest, kind)
        """,
        "digest",
    )
    op.execute("CREATE INDEX record_keys_record ON core.record_keys (record_id)")
    op.execute("CREATE INDEX record_keys_batch ON core.record_keys (batch_id)")
    _partitioned(
        "company_closure",
        """
        ancestor_id uuid NOT NULL,
        descendant_id uuid NOT NULL,
        depth integer NOT NULL CHECK (depth BETWEEN 0 AND 10),
        PRIMARY KEY (ancestor_id, descendant_id)
        """,
        "ancestor_id",
    )
    op.execute("CREATE INDEX company_closure_descendant ON core.company_closure (descendant_id)")
    for table in ("companies", "people", "record_keys", "company_closure"):
        _staff_only(table, "SELECT, INSERT, UPDATE, DELETE")

    op.execute("""
        CREATE TABLE core.jobs (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            kind text NOT NULL,
            payload jsonb NOT NULL,
            unique_key text,
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed')),
            -- It never goes back, because it is also the lock of the worker.
            attempt integer NOT NULL DEFAULT 0,
            -- The attempts up to this number do not count, because the job made progress.
            counted_from integer NOT NULL DEFAULT 0,
            run_at timestamptz NOT NULL DEFAULT now(),
            lease_until timestamptz,
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CHECK ((status = 'running') = (lease_until IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX jobs_unique ON core.jobs (kind, unique_key)
        WHERE status IN ('queued', 'running')
    """)
    op.execute("""
        CREATE INDEX jobs_open ON core.jobs (run_at, id) WHERE status IN ('queued', 'running')
    """)
    _staff_only("jobs", "SELECT, INSERT, UPDATE")


def downgrade() -> None:
    op.execute("DROP TABLE core.jobs, core.company_closure, core.record_keys, core.people")
    op.execute("DROP TABLE core.companies")
