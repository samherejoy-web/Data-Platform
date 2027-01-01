import asyncio
from collections.abc import Callable

import pytest
from alembic import command
from conftest import DatabaseUrls, alembic_config, remove_test_rows, run_as, scalars
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead.db import AccessContext, Database, Role, StaffRole


def member(account_id: str | None) -> AccessContext:
    return AccessContext("user-1", account_id, Role.member, None, False)


STAFF = AccessContext("staff-1", None, None, StaffRole.support, True)
ADD_VIEW = text(
    "INSERT INTO core.saved_views (account_id, owner_id, name, filters, columns)"
    " VALUES (:account, 'user-1', :name, '{}', '[]')"
)
NAMES = text("SELECT name FROM core.saved_views ORDER BY name")


@pytest.fixture
async def two_accounts(database: Database) -> Database:
    for account in ("a", "b"):
        async with database.session(member(account)) as session:
            await session.execute(ADD_VIEW, {"account": account, "name": f"view {account}"})
    return database


async def test_the_application_role_has_no_way_around_row_security(database: Database) -> None:
    async with database.session(member("a")) as session:
        role = (
            await session.execute(
                text(
                    "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles"
                    " WHERE rolname = current_user"
                )
            )
        ).one()
        owned = await session.scalar(
            text("SELECT count(*) FROM pg_class WHERE relowner = current_user::regrole")
        )

    assert tuple(role) == ("pl_app", False, False)
    assert owned == 0


async def test_an_account_sees_only_its_rows(two_accounts: Database) -> None:
    async with two_accounts.session(member("a")) as session:
        assert (await session.scalars(NAMES)).all() == ["view a"]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE core.saved_views SET name = 'changed' WHERE account_id = 'b' RETURNING id",
        "DELETE FROM core.saved_views WHERE account_id = 'b' RETURNING id",
    ],
)
async def test_an_account_cannot_change_rows_of_another(
    two_accounts: Database, statement: str
) -> None:
    async with two_accounts.session(member("a")) as session:
        assert (await session.execute(text(statement))).all() == []

    async with two_accounts.session(member("b")) as session:
        assert (await session.scalars(NAMES)).all() == ["view b"]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO core.saved_views (account_id, owner_id, name, filters, columns)"
        " VALUES ('b', 'user-1', 'planted', '{}', '[]')",
        "UPDATE core.saved_views SET account_id = 'b'",
    ],
)
async def test_an_account_cannot_put_a_row_into_another(
    two_accounts: Database, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with two_accounts.session(member("a")) as session:
            await session.execute(text(statement))


async def test_the_next_session_does_not_keep_the_account(two_accounts: Database) -> None:
    async with two_accounts.session(member("a")) as session:
        first = await session.scalar(text("SELECT pg_backend_pid()"))

    async with two_accounts.session(member(None)) as session:
        assert await session.scalar(text("SELECT pg_backend_pid()")) == first
        assert (await session.scalars(NAMES)).all() == []


async def test_only_staff_can_change_account_settings(database: Database) -> None:
    async with database.session(STAFF) as session:
        await session.execute(text("INSERT INTO core.account_settings (account_id) VALUES ('a')"))
    approve = text("UPDATE core.account_settings SET status = 'approved' RETURNING account_id")
    read = text("SELECT account_id, status, plan FROM core.account_settings")

    async with database.session(member("a")) as session:
        assert (await session.execute(approve)).all() == []
        assert [tuple(row) for row in await session.execute(read)] == [("a", "pending", "free")]
    async with database.session(member("b")) as session:
        assert (await session.execute(read)).all() == []


async def test_staff_without_two_factor_login_has_no_staff_access(database: Database) -> None:
    no_mfa = AccessContext("staff-1", None, None, StaffRole.superadmin, False)

    with pytest.raises(DBAPIError, match="row-level security"):
        async with database.session(no_mfa) as session:
            await session.execute(
                text("INSERT INTO core.account_settings (account_id) VALUES ('a')")
            )


# An account table is safe when row security is on, is forced and has a policy.
# Each expression of each policy must use the account or the staff setting.
# A missing expression takes the value of the other one, as PostgreSQL does.
_SETTING = "'app[.](account_id|staff)'"
_USING = "pg_get_expr(p.polqual, p.polrelid)"
_CHECK = "pg_get_expr(p.polwithcheck, p.polrelid)"
ACCOUNT_TABLES = text(
    "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity"  # noqa: S608 - constants only
    " AND EXISTS (SELECT FROM pg_policy p WHERE p.polrelid = c.oid)"
    " AND NOT EXISTS (SELECT FROM pg_policy p WHERE p.polrelid = c.oid AND NOT ("
    f" coalesce({_USING}, {_CHECK}, '') ~ {_SETTING}"
    f" AND coalesce({_CHECK}, {_USING}, '') ~ {_SETTING}))"
    " FROM pg_class c"
    " JOIN pg_namespace n ON n.oid = c.relnamespace"
    " JOIN pg_attribute a ON a.attrelid = c.oid"
    " WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p')"
    " AND a.attname = 'account_id' AND NOT a.attisdropped"
)


async def account_tables(database: Database) -> dict[str, bool]:
    async with database.session(member(None)) as session:
        return {table: ok for table, ok in await session.execute(ACCOUNT_TABLES)}


async def test_every_account_table_has_forced_row_security(database: Database) -> None:
    tables = await account_tables(database)

    assert {"account_settings", "saved_views"} <= set(tables)
    assert [table for table, ok in tables.items() if not ok] == []


async def test_an_account_table_with_a_weak_policy_is_found(
    own_database: DatabaseUrls,
) -> None:
    urls = own_database
    await run_as(
        urls.owner,
        "CREATE TABLE core.no_policy (account_id text)",
        "ALTER TABLE core.no_policy ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE core.no_policy FORCE ROW LEVEL SECURITY",
        "CREATE TABLE core.open_read (account_id text)",
        "ALTER TABLE core.open_read ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE core.open_read FORCE ROW LEVEL SECURITY",
        "CREATE POLICY anyone ON core.open_read USING (true)",
        "CREATE TABLE core.open_write (account_id text)",
        "ALTER TABLE core.open_write ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE core.open_write FORCE ROW LEVEL SECURITY",
        "CREATE POLICY anyone ON core.open_write"
        " USING (account_id = current_setting('app.account_id', true)) WITH CHECK (true)",
    )
    database = Database(urls.app)

    try:
        tables = await account_tables(database)
    finally:
        await database.dispose()

    assert sorted(table for table, ok in tables.items() if not ok) == [
        "no_policy",
        "open_read",
        "open_write",
    ]


async def test_a_lost_connection_is_replaced(
    database: Database, database_urls: DatabaseUrls
) -> None:
    async with database.session(member("a")) as session:
        first = await session.scalar(text("SELECT pg_backend_pid()"))
    # The pool still holds the connection that the server now closes.
    await run_as(database_urls.superuser, f"SELECT pg_terminate_backend({first}, 5000)")

    async with database.session(member("a")) as session:
        assert await session.scalar(text("SELECT pg_backend_pid()")) != first


async def test_the_empty_database_keeps_only_the_first_rows(
    own_database: DatabaseUrls,
) -> None:
    urls = own_database
    await run_as(
        urls.superuser,
        "INSERT INTO core.rate_versions (card, created_by, reason)"
        " VALUES ('{}', 'staff-1', 'A test row')",
        "UPDATE core.brand_versions SET status = 'archived'",
        "INSERT INTO core.brand_versions (status, version, product_name, accent, accent_ink)"
        " VALUES ('published', 2, 'Acme', '#ffffff', '#000000')",
    )

    await remove_test_rows(urls)

    rates = text("SELECT created_by FROM core.rate_versions")
    brands = text("SELECT product_name || ' ' || status FROM core.brand_versions")
    assert await scalars(urls.superuser, rates) == ["system"]
    assert await scalars(urls.superuser, brands) == ["ProofLead published"]


def test_migrations_go_up_down_and_up(make_database: Callable[[], DatabaseUrls]) -> None:
    urls = make_database()
    config = alembic_config(urls.owner)
    tables = text(
        "SELECT relname FROM pg_class WHERE relnamespace = to_regnamespace('core')"
        " AND relkind IN ('r', 'p') AND NOT relispartition"
        " AND relname <> 'alembic_version' ORDER BY relname"
    )

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert asyncio.run(scalars(urls.superuser, tables)) == []
    command.upgrade(config, "head")

    assert asyncio.run(scalars(urls.superuser, tables)) == [
        "account_settings",
        "account_suppressions",
        "api_calls",
        "api_keys",
        "audit_log",
        "billing_accounts",
        "bounce_items",
        "bounce_reports",
        "brand_versions",
        "check_service",
        "companies",
        "company_closure",
        "company_logos",
        "company_moves",
        "company_signals",
        "credit_changes",
        "credit_holds",
        "credit_ledger",
        "credit_limits",
        "credit_lots",
        "deliveries",
        "delivery_companies",
        "email_checks",
        "export_rows",
        "exports",
        "field_defs",
        "gate_versions",
        "import_batches",
        "import_parts",
        "import_rejects",
        "import_templates",
        "index_queue",
        "jobs",
        "list_audit_uses",
        "list_audits",
        "mail_domains",
        "mail_slots",
        "oauth_clients",
        "oauth_requests",
        "oauth_tokens",
        "opt_outs",
        "payment_events",
        "payment_links",
        "payment_lots",
        "payment_orders",
        "payment_reversals",
        "payments",
        "people",
        "plan_versions",
        "provider_plans",
        "rate_versions",
        "record_hashes",
        "record_keys",
        "record_merges",
        "record_sources",
        "reveals",
        "review_pairs",
        "saved_views",
        "signal_sources",
        "suppression_reversals",
        "suppressions",
        "view_sessions",
    ]
