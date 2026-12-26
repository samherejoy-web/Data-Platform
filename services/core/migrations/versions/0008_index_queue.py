"""The queue of records that the search index must read again.

Triggers fill it in the transaction of the change, so no writer can forget it.
A row has no personal data. The worker deletes it after OpenSearch accepted the document.
"""

import time

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_STAFF = "nullif(current_setting('app.staff', true), '') IS NOT NULL"
_TABLES = {"people": "person", "companies": "company"}
# Each load writes these columns again, also if the record is the same.
_NOISE = "'{changed_at,updated_date,company_updated_date}'::text[]"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.index_queue (
            id bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
            entity text NOT NULL CHECK (entity IN ('person', 'company')),
            record_id uuid NOT NULL,
            -- For a company: its people after this ID must also go to the queue.
            people_after uuid,
            queued_at timestamptz NOT NULL DEFAULT now(),
            CHECK (people_after IS NULL OR entity = 'company')
        )
    """)
    # The version of a document. The first number is the time, so that a new database never starts
    # below the numbers of an old index.
    op.execute(f"CREATE SEQUENCE core.index_version START WITH {time.time_ns() // 1000}")
    op.execute("GRANT USAGE ON SEQUENCE core.index_version TO pl_app")
    op.execute("ALTER TABLE core.index_queue ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE core.index_queue FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY staff_all ON core.index_queue USING ({_STAFF})")
    op.execute("GRANT SELECT, INSERT, DELETE ON core.index_queue TO pl_app")
    first = "'00000000-0000-0000-0000-000000000000'::uuid"
    for table, entity in _TABLES.items():
        after = first if entity == "company" else "NULL::uuid"
        target = "INSERT INTO core.index_queue (entity, record_id, people_after)"
        # A new company has no people yet, and a company that goes away has none.
        op.execute(f"""
            CREATE FUNCTION core.queue_{table}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'UPDATE' THEN
                    {target}
                    SELECT '{entity}', n.id, {after}
                    FROM new_rows n JOIN old_rows o ON o.id = n.id
                    WHERE to_jsonb(n) - {_NOISE} IS DISTINCT FROM to_jsonb(o) - {_NOISE}
                    ORDER BY n.id;
                ELSIF TG_OP = 'INSERT' THEN
                    {target} SELECT '{entity}', id, NULL FROM new_rows ORDER BY id;
                ELSE
                    {target} SELECT '{entity}', id, NULL FROM old_rows ORDER BY id;
                END IF;
                RETURN NULL;
            END $$
        """)  # noqa: S608 - fixed names
        for event, tables in (
            ("INSERT", "NEW TABLE AS new_rows"),
            ("UPDATE", "OLD TABLE AS old_rows NEW TABLE AS new_rows"),
            ("DELETE", "OLD TABLE AS old_rows"),
        ):
            op.execute(f"""
                CREATE TRIGGER queue_{event.lower()} AFTER {event} ON core.{table}
                REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION core.queue_{table}()
            """)


def downgrade() -> None:
    for table in _TABLES:
        for event in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER queue_{event} ON core.{table}")
        op.execute(f"DROP FUNCTION core.queue_{table}()")
    op.execute("DROP TABLE core.index_queue")
    op.execute("DROP SEQUENCE core.index_version")
