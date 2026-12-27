"""The company tree: the decisions of the staff, and the indexes that find a parent."""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    # The newest row of a company counts. With `decided` false, the files decide again.
    # A row stays after its companies, so a company ID has no foreign key.
    op.execute("""
        CREATE TABLE core.company_moves (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            company_id uuid NOT NULL,
            decided boolean NOT NULL,
            parent_id uuid,
            relation text CHECK (relation IN ('subsidiary', 'branch', 'brand', 'gcc_unit')),
            reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (parent_id <> company_id),
            CHECK ((parent_id IS NULL) = (relation IS NULL)),
            CHECK (decided OR parent_id IS NULL)
        )
    """)
    op.execute("CREATE INDEX company_moves_newest ON core.company_moves (company_id, id DESC)")
    op.execute("ALTER TABLE core.company_moves ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute("ALTER TABLE core.company_moves FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.company_moves USING ({_STAFF})")
    op.execute(
        "GRANT SELECT, INSERT (company_id, decided, parent_id, relation, reason, created_by)"
        " ON core.company_moves TO pl_app"
    )
    op.execute(
        "CREATE INDEX companies_domain ON core.companies (domain)"
        " WHERE status = 'active' AND domain IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX companies_parent_domain ON core.companies (parent_domain)"
        " WHERE parent_domain IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX companies_parent_name ON core.companies (id)"
        " WHERE status = 'active' AND parent_company IS NOT NULL AND parent_id IS NULL"
    )
    op.execute(
        "CREATE INDEX companies_name ON core.companies (lower(company_name))"
        " WHERE status = 'active'"
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX core.companies_name, core.companies_parent_name,"
        " core.companies_parent_domain, core.companies_domain"
    )
    op.execute("DROP TABLE core.company_moves")
