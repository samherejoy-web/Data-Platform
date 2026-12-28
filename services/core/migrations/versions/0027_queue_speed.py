"""Fast triggers for a statement that changes many records.

PL/pgSQL keeps the plan of a statement. The plan came from a small change, so a later large change
compared each new row with each old row.
"""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A hash join is good for each number of rows.
    for table in ("people", "companies"):
        op.execute(f"ALTER FUNCTION core.queue_{table}() SET enable_nestloop = off")
    # This one also needs the index of the tree, so it gets a new plan each time.
    op.execute("""
        DO $do$
        DECLARE
            body text := (SELECT prosrc FROM pg_proc WHERE oid = 'core.queue_units'::regproc);
        BEGIN
            body := replace(body, 'INSERT INTO', 'EXECUTE $q$ INSERT INTO');
            body := replace(body, 'ORDER BY t.descendant_id;', 'ORDER BY t.descendant_id $q$;');
            EXECUTE format(
                'CREATE OR REPLACE FUNCTION core.queue_units() RETURNS trigger'
                ' LANGUAGE plpgsql AS %L', body);
        END $do$
    """)


def downgrade() -> None:
    for table in ("people", "companies"):
        op.execute(f"ALTER FUNCTION core.queue_{table}() RESET enable_nestloop")
    op.execute("""
        DO $do$
        DECLARE
            body text := (SELECT prosrc FROM pg_proc WHERE oid = 'core.queue_units'::regproc);
        BEGIN
            EXECUTE format(
                'CREATE OR REPLACE FUNCTION core.queue_units() RETURNS trigger'
                ' LANGUAGE plpgsql AS %L',
                replace(replace(body, 'EXECUTE $q$ ', ''), ' $q$;', ';'));
        END $do$
    """)
