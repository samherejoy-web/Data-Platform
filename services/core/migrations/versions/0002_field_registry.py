"""The field registry.

Fields are global, so the table has no account_id. All users read it. Only staff write it.
pl_app has no DELETE right, so a key stays taken.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.field_defs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            key text NOT NULL UNIQUE CHECK (key ~ '^[a-z][a-z0-9_]{1,47}$'),
            label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 80),
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            type text NOT NULL CHECK (type IN ('text', 'keyword', 'keyword_list', 'integer',
                'decimal', 'boolean', 'date', 'url', 'email', 'phone')),
            group_name text NOT NULL CHECK (char_length(group_name) BETWEEN 1 AND 80),
            synonyms text[] NOT NULL DEFAULT '{}',
            position integer NOT NULL,
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'archived', 'purged')),
            storage text NOT NULL CHECK (storage IN ('column', 'attributes')),
            filterable boolean NOT NULL DEFAULT false,
            sortable boolean NOT NULL DEFAULT false,
            visible boolean NOT NULL DEFAULT true,
            exportable boolean NOT NULL DEFAULT true,
            personal_data boolean NOT NULL DEFAULT false,
            min_plan text,
            version integer NOT NULL DEFAULT 1,
            archived_at timestamptz,
            CHECK ((status = 'active') = (archived_at IS NULL)),
            CHECK (type NOT IN ('email', 'phone')
                OR (personal_data AND NOT filterable AND NOT sortable))
        )
    """)
    op.execute("ALTER TABLE core.field_defs ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute("ALTER TABLE core.field_defs FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY all_read ON core.field_defs FOR SELECT USING (true)")
    op.execute(f"CREATE POLICY staff_all ON core.field_defs USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, UPDATE ON core.field_defs TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.field_defs")
