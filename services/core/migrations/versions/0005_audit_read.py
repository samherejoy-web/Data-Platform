"""Only a staff session reads the audit log. Indexes for the filters of the audit list.

Each session must still add rows, and a new row needs the ID and the hash of the last row.
core.audit_last() gives these two values and nothing else. It runs with the rights of
the owner, and a policy lets the owner read the rows.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"


def upgrade() -> None:
    op.execute("ALTER TABLE core.audit_log ENABLE ROW LEVEL SECURITY")
    # FORCE applies the policies to the table owner too.
    op.execute("ALTER TABLE core.audit_log FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_read ON core.audit_log FOR SELECT USING ({_STAFF})")
    # CURRENT_USER is the role that runs the migrations. It also owns the function.
    op.execute("CREATE POLICY owner_read ON core.audit_log FOR SELECT TO CURRENT_USER USING (true)")
    op.execute("CREATE POLICY any_add ON core.audit_log FOR INSERT WITH CHECK (true)")

    # The fixed search_path stops a caller from putting other objects in front.
    op.execute("""
        CREATE FUNCTION core.audit_last() RETURNS TABLE (id bigint, hash bytea)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT a.id, a.hash FROM core.audit_log a ORDER BY a.id DESC LIMIT 1
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION core.audit_last() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION core.audit_last() TO pl_app")

    # The list shows the newest row first, so the ID is the second column.
    op.execute("CREATE INDEX audit_log_actor ON core.audit_log (actor_id, id)")
    op.execute("CREATE INDEX audit_log_action ON core.audit_log (action, id)")
    op.execute("CREATE INDEX audit_log_at ON core.audit_log (at)")


def downgrade() -> None:
    op.execute("DROP INDEX core.audit_log_actor, core.audit_log_action, core.audit_log_at")
    op.execute("DROP FUNCTION core.audit_last()")
    for policy in ("staff_read", "owner_read", "any_add"):
        op.execute(f"DROP POLICY {policy} ON core.audit_log")
    op.execute("ALTER TABLE core.audit_log NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.audit_log DISABLE ROW LEVEL SECURITY")
