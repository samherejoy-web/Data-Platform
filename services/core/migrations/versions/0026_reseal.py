"""A change of the data key: the rights for it, and no work for the search index."""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

_TABLES = ("people", "companies")


def _trigger(table: str, condition: str) -> None:
    op.execute(f"DROP TRIGGER queue_update ON core.{table}")
    op.execute(f"""
        CREATE TRIGGER queue_update AFTER UPDATE ON core.{table}
        REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
        FOR EACH STATEMENT {condition} EXECUTE FUNCTION core.queue_{table}()
    """)


def upgrade() -> None:
    for table in _TABLES:
        _trigger(table, "WHEN (coalesce(current_setting('app.reseal', true), '') = '')")
    op.execute("GRANT UPDATE (filters) ON core.exports TO pl_app")
    op.execute("GRANT UPDATE (content) ON core.export_rows TO pl_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (filters) ON core.exports FROM pl_app")
    op.execute("REVOKE UPDATE (content) ON core.export_rows FROM pl_app")
    for table in _TABLES:
        _trigger(table, "")
