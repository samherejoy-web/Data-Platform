"""Addresses: an alert for a new address of a key, and a limit for each visitor at the sign-in."""

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A keyed hash of the network address. NULL: a connection, or a call from before this version.
    op.execute("ALTER TABLE core.api_calls ADD address_digest bytea")
    op.execute("ALTER TABLE core.api_calls ADD new_address boolean NOT NULL DEFAULT false")
    op.execute(
        "CREATE INDEX api_calls_address ON core.api_calls (key_id, address_digest)"
        " WHERE address_digest IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX api_calls_new_address ON core.api_calls (key_id, at) WHERE new_address"
    )
    op.execute("ALTER TABLE core.oauth_requests ADD address_digest bytea")
    op.execute(
        "CREATE INDEX oauth_requests_address ON core.oauth_requests (address_digest, ends_at)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE core.oauth_requests DROP address_digest")
    op.execute("ALTER TABLE core.api_calls DROP new_address, DROP address_digest")
