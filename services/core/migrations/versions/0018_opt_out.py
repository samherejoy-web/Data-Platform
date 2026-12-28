"""The links of the opt-out page.

A row holds a hash of the token and a keyed hash of the address, and no contact value.
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.opt_outs (
            token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash) = 32),
            digest bytea NOT NULL CHECK (octet_length(digest) = 32),
            created_at timestamptz NOT NULL DEFAULT now(),
            used_at timestamptz
        )
    """)
    op.execute("CREATE INDEX opt_outs_old ON core.opt_outs (created_at)")
    op.execute("ALTER TABLE core.opt_outs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.opt_outs FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.opt_outs USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, DELETE, UPDATE (used_at) ON core.opt_outs TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.opt_outs")
