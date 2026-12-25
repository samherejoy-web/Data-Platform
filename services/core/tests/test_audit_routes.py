import asyncio
import base64
from collections.abc import Callable
from typing import Any

import pytest
from conftest import DatabaseUrls, claims, run_as, scalars, sign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from prooflead import audit_routes
from prooflead.app import create_app
from prooflead.audit import ChainResult, record, verify_chain
from prooflead.config import Settings
from prooflead.db import AccessContext, Database, StaffRole

PATHS = ("/v1/admin/audit", "/v1/admin/audit/actions", "/v1/admin/audit/chain")


@pytest.fixture
def app(make_settings: Callable[..., Settings], database_urls: DatabaseUrls) -> FastAPI:
    return create_app(make_settings(database_url=database_urls.app))


def headers(staff: str | None = "compliance", mfa: bool = True) -> dict[str, str]:
    token = sign(claims(sub="staff-1", acc=None, role=None, staff=staff, mfa=mfa))
    return {"authorization": f"Bearer {token}"}


def add(urls: DatabaseUrls, *entries: tuple[str, str]) -> None:
    """Adds one audit row for each pair of actor and action."""

    async def write() -> None:
        database = Database(urls.app)
        try:
            for number, (actor, action) in enumerate(entries, start=1):
                ctx = AccessContext(actor, None, None, StaffRole.operations, True)
                async with database.session(ctx) as session:
                    await record(
                        session,
                        ctx,
                        action,
                        f"thing:{number}",
                        {"label": "Old"},
                        {"label": "New"},
                        "A reason",
                    )
        finally:
            await database.dispose()

    asyncio.run(write())


def get(client: TestClient, path: str = "/v1/admin/audit", **params: str) -> Any:
    response = client.get(path, params=params, headers=headers())
    assert response.status_code == 200, response.text
    return response.json()


def ids(client: TestClient, **params: str) -> list[int]:
    return [row["id"] for row in get(client, **params)["rows"]]


def assert_invalid(client: TestClient, name: str, value: str) -> None:
    response = client.get("/v1/admin/audit", params={name: value}, headers=headers())
    assert response.status_code == 422, response.text
    assert set(response.json()["error"]["fields"]) == {name}


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("role", ["superadmin", "compliance"])
def test_superadmin_and_compliance_can_read(client: TestClient, path: str, role: str) -> None:
    assert client.get(path, headers=headers(role)).status_code == 200


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    ("staff", "mfa", "code"),
    [
        ("support", True, "forbidden"),
        ("operations", True, "forbidden"),
        ("finance", True, "forbidden"),
        (None, True, "forbidden"),
        ("compliance", False, "mfa_required"),
    ],
)
def test_others_cannot_read(
    client: TestClient, path: str, staff: str | None, mfa: bool, code: str
) -> None:
    response = client.get(path, headers=headers(staff, mfa))

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == code


def test_a_row_has_these_values_and_no_hashes(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    add(database_urls, ("staff-9", "field.update"))

    page = get(client)

    [row] = page["rows"]
    assert row.pop("at").endswith("Z")
    assert row == {
        "id": 1,
        "actor_id": "staff-9",
        "staff_role": "operations",
        "action": "field.update",
        "target": "thing:1",
        "before": {"label": "Old"},
        "after": {"label": "New"},
        "reason": "A reason",
    }
    assert page["next_cursor"] is None


def test_an_empty_log(client: TestClient) -> None:
    assert get(client) == {"rows": [], "next_cursor": None}
    assert get(client, "/v1/admin/audit/actions") == []
    assert get(client, "/v1/admin/audit/chain") == {
        "ok": True,
        "first_bad_id": None,
        "checked": 0,
        "next_after": None,
    }


def test_pages_have_50_rows_newest_first(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(database_urls, *[("staff-1", "field.update")] * 101)

    first = get(client)
    second = get(client, cursor=first["next_cursor"])
    # A new row does not move the rows of a later page.
    add(database_urls, ("staff-1", "field.update"))
    third = get(client, cursor=second["next_cursor"])

    assert [row["id"] for row in first["rows"]] == list(range(101, 51, -1))
    assert [row["id"] for row in second["rows"]] == list(range(51, 1, -1))
    assert [row["id"] for row in third["rows"]] == [1]
    assert third["next_cursor"] is None


def test_a_full_last_page_has_no_cursor(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(database_urls, *[("staff-1", "field.update")] * 50)

    assert get(client)["next_cursor"] is None


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "5",
        "not a cursor",
        "é",
        "a" * 1000,
        encode(b"0"),
        encode(b"-1"),
        encode(b"05"),
        encode(b" 5"),
        encode(b"five"),
        encode(b"\xff"),
        encode(str(2**63).encode()),
    ],
)
def test_a_bad_cursor_is_refused(client: TestClient, cursor: str) -> None:
    assert_invalid(client, "cursor", cursor)


def test_filter_by_actor_and_action(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(
        database_urls,
        ("staff-1", "field.update"),
        ("staff-2", "field.update"),
        ("staff-1", "rate.create"),
        ("staff-10", "field.update.more"),
    )

    assert ids(client, actor="staff-1") == [3, 1]
    assert ids(client, action="field.update") == [2, 1]
    assert ids(client, actor="staff-1", action="field.update") == [1]
    assert ids(client, actor="staff") == []
    assert ids(client, action="FIELD.UPDATE") == []


def test_filter_by_time(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(database_urls, *[("staff-1", "field.update")] * 4)
    at = {row["id"]: row["at"] for row in get(client)["rows"]}

    # The start is included, and the end is not.
    assert ids(client, **{"from": at[2], "to": at[4]}) == [3, 2]
    assert ids(client, **{"from": at[3]}) == [4, 3]
    assert ids(client, to=at[3]) == [2, 1]
    assert ids(client, to="2000-01-01T00:00:00+02:00") == []


def test_filters_stay_across_pages(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(database_urls, *[("staff-1", "field.update"), ("staff-2", "field.update")] * 51)

    first = get(client, actor="staff-2")
    second = get(client, actor="staff-2", cursor=first["next_cursor"])

    assert [row["id"] for row in first["rows"]] == list(range(102, 2, -2))
    assert [row["id"] for row in second["rows"]] == [2]


@pytest.mark.parametrize("name", ["from", "to"])
@pytest.mark.parametrize(
    "value",
    [
        "",
        "yesterday",
        "2026-12-24",
        "2026-12-24T10:00:00",
        # These times are outside the range that a time in UTC can have.
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
        # A bare number is not a time. Without a check it means seconds since 1970.
        "2026",
        "1700000000",
        "+1700000000",
        "-5",
        "1700000000.5",
    ],
)
def test_a_bad_time_is_refused(client: TestClient, name: str, value: str) -> None:
    assert_invalid(client, name, value)


@pytest.mark.parametrize("name", ["actor", "action"])
@pytest.mark.parametrize("value", ["", "a\x00b", "a b", "a" * 201])
def test_a_bad_text_filter_is_refused(client: TestClient, name: str, value: str) -> None:
    assert_invalid(client, name, value)


def test_the_actions_of_the_log(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(
        database_urls,
        ("staff-1", "rate.create"),
        ("staff-1", "field.update"),
        ("staff-2", "rate.create"),
    )

    assert get(client, "/v1/admin/audit/actions") == ["field.update", "rate.create"]


def test_the_chain_route_finds_a_changed_row(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    add(database_urls, *[("staff-1", "field.update")] * 3)
    path = "/v1/admin/audit/chain"
    assert get(client, path) == {
        "ok": True,
        "first_bad_id": None,
        "checked": 3,
        "next_after": None,
    }

    asyncio.run(
        run_as(
            database_urls.superuser,
            "SET session_replication_role = replica",
            "UPDATE core.audit_log SET target = 'other' WHERE id = 2",
        )
    )

    assert get(client, path) == {
        "ok": False,
        "first_bad_id": 2,
        "checked": 2,
        "next_after": None,
    }


def test_the_chain_route_checks_in_parts(
    client: TestClient, database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_routes, "CHAIN_PART", 2)
    add(database_urls, *[("staff-1", "field.update")] * 5)
    path = "/v1/admin/audit/chain"

    parts = [get(client, path)]
    while parts[-1]["next_after"] is not None:
        parts.append(get(client, path, after=str(parts[-1]["next_after"])))

    assert [part["checked"] for part in parts] == [2, 2, 1]
    assert [part["next_after"] for part in parts] == [2, 4, None]
    assert all(part["ok"] for part in parts)


@pytest.mark.parametrize("after", ["-1", "x", "1.5", str(2**63)])
def test_the_chain_route_refuses_a_wrong_start(
    client: TestClient, database_urls: DatabaseUrls, after: str
) -> None:
    add(database_urls, *[("staff-1", "field.update")] * 3)

    response = client.get("/v1/admin/audit/chain", params={"after": after}, headers=headers())

    assert response.status_code == 422, response.text
    assert list(response.json()["error"]["fields"]) == ["after"]


def test_a_later_part_shows_a_changed_row(
    client: TestClient, database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_routes, "CHAIN_PART", 2)
    add(database_urls, *[("staff-1", "field.update")] * 5)
    change = "UPDATE core.audit_log SET target = 'other' WHERE id = 4"
    asyncio.run(run_as(database_urls.superuser, "SET session_replication_role = replica", change))
    path = "/v1/admin/audit/chain"

    assert get(client, path)["next_after"] == 2
    part = get(client, path, after="2")
    assert (part["ok"], part["first_bad_id"]) == (False, 4)


def test_a_log_that_became_shorter_is_a_conflict(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    add(database_urls, ("staff-1", "field.update"))

    response = client.get("/v1/admin/audit/chain", params={"after": "2"}, headers=headers())

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "log_changed"


def test_one_chain_check_at_a_time(client: TestClient, database_urls: DatabaseUrls) -> None:
    path = "/v1/admin/audit/chain"

    async def get_during_a_check() -> Any:
        engine = create_async_engine(database_urls.app)
        try:
            # This transaction holds the lock, as a check that runs does.
            async with engine.begin() as connection:
                assert await connection.scalar(text("SELECT pg_try_advisory_xact_lock(7266003)"))
                return await asyncio.to_thread(client.get, path, headers=headers())
        finally:
            await engine.dispose()

    response = asyncio.run(get_during_a_check())

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "check_running"
    # The lock ends with the transaction, so the next checks can run.
    get(client, path)
    get(client, path)


def test_a_chain_check_holds_the_lock(
    client: TestClient, database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    taken: list[object] = []

    async def check(session: AsyncSession, after: int, limit: int) -> ChainResult:
        query = text("SELECT pg_try_advisory_xact_lock(7266003)")
        taken.extend(await scalars(database_urls.app, query))
        return await verify_chain(session, after, limit)

    monkeypatch.setattr(audit_routes, "verify_chain", check)

    get(client, "/v1/admin/audit/chain")

    assert taken == [False]


def test_a_read_makes_no_audit_row(client: TestClient, database_urls: DatabaseUrls) -> None:
    add(database_urls, ("staff-1", "field.update"))

    for path in PATHS:
        get(client, path)

    count = text("SELECT count(*) FROM core.audit_log")
    assert asyncio.run(scalars(database_urls.superuser, count)) == [1]


def test_the_filters_have_indexes(database_urls: DatabaseUrls) -> None:
    columns = text(
        "SELECT substring(indexdef FROM '\\((.*)\\)$') FROM pg_indexes"
        " WHERE schemaname = 'core' AND tablename = 'audit_log' ORDER BY 1"
    )

    assert asyncio.run(scalars(database_urls.superuser, columns)) == [
        "action, id",
        "actor_id, id",
        "at",
        "id",
    ]
