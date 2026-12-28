"""A new country or industry of a company also changes the mark of the companies below it."""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

_KEYS = ("company_country", "industry", "industry_group", "sub_industry")


def upgrade() -> None:
    changed = " OR ".join(
        f"coalesce(to_jsonb(n) ->> '{key}', n.attributes ->> '{key}')"
        f" IS DISTINCT FROM coalesce(to_jsonb(o) ->> '{key}', o.attributes ->> '{key}')"
        for key in _KEYS
    )
    op.execute(f"""
        CREATE FUNCTION core.queue_units() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO core.index_queue (entity, record_id, people_after)
            SELECT DISTINCT 'company', t.descendant_id,
                '00000000-0000-0000-0000-000000000000'::uuid
            FROM new_rows n JOIN old_rows o ON o.id = n.id
            JOIN core.company_closure t ON t.ancestor_id = n.id
            WHERE {changed}
            ORDER BY t.descendant_id;
            RETURN NULL;
        END $$
    """)  # noqa: S608 - fixed names
    op.execute("""
        CREATE TRIGGER queue_units AFTER UPDATE ON core.companies
        REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
        FOR EACH STATEMENT EXECUTE FUNCTION core.queue_units()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER queue_units ON core.companies")
    op.execute("DROP FUNCTION core.queue_units()")
