"""The versions of the market gates.

The gates are global, so the table has no account_id. Only a staff session or the worker reads
them. The version with the highest ID is active. A version never changes and never goes away.
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
# The countries of the European Economic Area, and the United Kingdom.
_REFUSED = (
    "AT BE BG CY CZ DE DK EE ES FI FR GB GR HR HU IE IS IT LI LT LU LV MT NL NO PL PT RO SE SI SK"
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.gate_versions (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            gates jsonb NOT NULL,
            created_by text NOT NULL,
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Add the first version before row security, which also applies to the owner.
    op.execute(f"""
        INSERT INTO core.gate_versions (gates, created_by, reason) VALUES (
            jsonb_build_object(
                'open', jsonb_build_array(
                    jsonb_build_object('country', 'IN', 'field_class', 'all', 'plans', NULL),
                    jsonb_build_object('country', 'US', 'field_class', 'all', 'plans', NULL)
                ),
                'refused_buyers', to_jsonb(string_to_array('{_REFUSED}', ' '))
            ),
            'system',
            'Start values'
        )
    """)  # noqa: S608 - a fixed list
    op.execute("ALTER TABLE core.gate_versions ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute("ALTER TABLE core.gate_versions FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.gate_versions USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT ON core.gate_versions TO pl_app")
    # pl_app has no right to change or delete. The trigger also stops the owner.
    op.execute("""
        CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON core.gate_versions
        FOR EACH STATEMENT EXECUTE FUNCTION core.refuse_change()
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.gate_versions")
