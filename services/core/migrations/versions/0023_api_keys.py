"""The keys of the public API, and the record of each call."""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

_ACCOUNT = "account_id = nullif(current_setting('app.account_id', true), '')"
_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.api_keys (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            account_id text NOT NULL,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            -- The first characters, so that a person can recognise the key.
            start text NOT NULL,
            digest bytea NOT NULL UNIQUE,
            scopes text[] NOT NULL
                CHECK (scopes <@ ARRAY['search', 'reveal', 'export'] AND cardinality(scopes) > 0),
            -- NULL: the owner gave no limit, so the key cannot spend credits.
            daily_credits integer CHECK (daily_credits >= 0),
            daily_records integer NOT NULL DEFAULT 10000 CHECK (daily_records > 0),
            ends_at timestamptz,
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            suspended_at timestamptz,
            suspended_reason text,
            removed_at timestamptz,
            CHECK ((suspended_at IS NULL) = (suspended_reason IS NULL))
        )
    """)
    op.execute(
        "CREATE INDEX api_keys_account ON core.api_keys (account_id) WHERE removed_at IS NULL"
    )
    op.execute("""
        CREATE TABLE core.api_calls (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            key_id uuid NOT NULL,
            account_id text NOT NULL,
            action text NOT NULL,
            -- A keyed hash. The filters can hold a name, so they are not here.
            query_hash bytea,
            at timestamptz NOT NULL DEFAULT clock_timestamp(),
            records integer NOT NULL DEFAULT 0,
            credits integer NOT NULL DEFAULT 0,
            -- NULL: the call did not end.
            status smallint
        )
    """)
    op.execute("CREATE INDEX api_calls_key ON core.api_calls (key_id, at)")
    op.execute("CREATE INDEX api_calls_at ON core.api_calls (at)")
    for table in ("api_keys", "api_calls"):
        op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
        # FORCE applies the policies to the table owner too.
        op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY own_read ON core.{table} FOR SELECT USING ({_ACCOUNT})")
        op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (suspended_at, suspended_reason, removed_at, daily_credits)"
        " ON core.api_keys TO pl_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, DELETE, UPDATE (records, credits, status, query_hash)"
        " ON core.api_calls TO pl_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE core.api_calls, core.api_keys")
