"""Connections: an assistant signs in with OAuth, and works as a key of the account.

A connection is a row of core.api_keys with a client. So the limits, the calls and the ledger of a
key also apply to it.
"""

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_TABLES = ("oauth_clients", "oauth_requests", "oauth_tokens")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.oauth_clients (
            id text PRIMARY KEY,
            -- The assistant wrote all of this, so nobody examined it.
            metadata jsonb NOT NULL,
            -- A keyed hash of the network address, for the limit.
            address_digest bytea NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- NULL: no person approved it. It goes away after a day.
            approved_at timestamptz
        )
    """)
    op.execute("CREATE INDEX oauth_clients_new ON core.oauth_clients (address_digest, created_at)")
    op.execute("ALTER TABLE core.api_keys ADD client_id text REFERENCES core.oauth_clients")
    op.execute("CREATE INDEX api_keys_client ON core.api_keys (client_id)")
    op.execute("""
        CREATE TABLE core.oauth_requests (
            digest bytea PRIMARY KEY,
            client_id text NOT NULL REFERENCES core.oauth_clients ON DELETE CASCADE,
            redirect_uri text NOT NULL,
            redirect_given boolean NOT NULL,
            state text,
            challenge text NOT NULL,
            scopes text[] NOT NULL,
            ends_at timestamptz NOT NULL,
            -- A person allowed or refused the request.
            decided_at timestamptz,
            -- Only an allowed request has these values.
            key_id uuid REFERENCES core.api_keys,
            code_digest bytea UNIQUE,
            code_ends_at timestamptz,
            code_used_at timestamptz
        )
    """)
    op.execute("CREATE INDEX oauth_requests_client ON core.oauth_requests (client_id)")
    op.execute("""
        CREATE TABLE core.oauth_tokens (
            digest bytea PRIMARY KEY,
            key_id uuid NOT NULL REFERENCES core.api_keys,
            kind text NOT NULL CHECK (kind IN ('access', 'refresh')),
            scopes text[] NOT NULL,
            ends_at timestamptz NOT NULL,
            used_at timestamptz
        )
    """)
    op.execute("CREATE INDEX oauth_tokens_key ON core.oauth_tokens (key_id)")
    for table in _TABLES:
        op.execute(f"ALTER TABLE core.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE core.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY staff_all ON core.{table} USING ({_STAFF})")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON core.{table} TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.oauth_tokens, core.oauth_requests")
    op.execute("ALTER TABLE core.api_keys DROP client_id")
    op.execute("DROP TABLE core.oauth_clients")
