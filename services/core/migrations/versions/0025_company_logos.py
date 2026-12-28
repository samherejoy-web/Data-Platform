"""The logos of the companies. A logo belongs to a domain, so it survives a merge of records."""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.company_logos (
            domain text PRIMARY KEY,
            -- NULL: the address gave no usable image.
            key text,
            source text NOT NULL CHECK (source IN ('staff', 'copy')),
            source_url text,
            updated_by text,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX company_logos_key ON core.company_logos (key)")
    op.execute("ALTER TABLE core.company_logos ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.company_logos FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.company_logos USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON core.company_logos TO pl_app")
    op.execute(
        "CREATE INDEX companies_logo ON core.companies (id)"
        " WHERE attributes ? 'logo_url' AND domain IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX core.companies_logo")
    op.execute("DROP TABLE core.company_logos")
