"""Credit rate versions.

The versions are global, so the table has no account_id. Each session can read them.
Only a staff session can write them. A version does not change. Only a version that
has not started can be deleted.
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    # A newer version has a larger id. This breaks a tie of two start times.
    op.execute("""
        CREATE TABLE core.rate_versions (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            starts_at timestamptz NOT NULL DEFAULT now(),
            card jsonb NOT NULL,
            created_by text NOT NULL,
            reason text NOT NULL CHECK (char_length(btrim(reason)) >= 5),
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (starts_at >= created_at)
        )
    """)
    op.execute("CREATE INDEX rate_versions_start ON core.rate_versions (starts_at DESC, id DESC)")
    # Add the first version before row security, which also applies to the owner.
    op.execute("""
        INSERT INTO core.rate_versions (card, created_by, reason) VALUES (
            jsonb_build_object(
                'email_record', 1,
                'mobile_phone', 5,
                'other_phone', 2,
                'companies_per_credit', 5,
                'repeat_free_months', 12,
                'bounce_days', 14,
                'free_plan_credits', 25,
                'approval_over_records', 25,
                'daily_export_limit', 10000,
                'rollover_months', 1,
                'pack_expiry_months', 12,
                'grace_days', 3,
                'plans', jsonb_build_object()
            ),
            'system',
            'Start values'
        )
    """)
    op.execute("ALTER TABLE core.rate_versions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.rate_versions FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY read_all ON core.rate_versions FOR SELECT USING (true)")
    op.execute(f"CREATE POLICY staff_all ON core.rate_versions USING ({_STAFF})")

    # pl_app has no right to update rows. The triggers also stop the owner.
    op.execute("""
        CREATE FUNCTION core.refuse_rate_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'rate_versions is append-only';
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER append_only BEFORE UPDATE OR TRUNCATE ON core.rate_versions
        FOR EACH STATEMENT EXECUTE FUNCTION core.refuse_rate_change()
    """)
    op.execute("""
        CREATE FUNCTION core.refuse_started_rate_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.starts_at <= clock_timestamp() THEN
                RAISE EXCEPTION 'this rate version has started';
            END IF;
            RETURN OLD;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER keep_started BEFORE DELETE ON core.rate_versions
        FOR EACH ROW EXECUTE FUNCTION core.refuse_started_rate_delete()
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON core.rate_versions TO pl_app")


def downgrade() -> None:
    op.execute("DROP TABLE core.rate_versions")
    op.execute("DROP FUNCTION core.refuse_rate_change(), core.refuse_started_rate_delete()")
