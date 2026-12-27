import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import DatabaseUrls, claims, run_as, scalars, sign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.rates.models import DEFAULT_CARD, PartialRateCard, RateCard
from prooflead.rates.service import active, quote

START = {
    "email_record": 1,
    "mobile_phone": 5,
    "other_phone": 2,
    "companies_per_credit": 5,
    "repeat_free_months": 12,
    "bounce_days": 14,
    "free_plan_credits": 25,
    "approval_over_records": 25,
    "daily_export_limit": 10000,
    "rollover_months": 1,
    "pack_expiry_months": 12,
    "grace_days": 3,
}
CARD: dict[str, object] = START | {"plans": {}}
DEARER = CARD | {"email_record": 2}
FINANCE = AccessContext("staff-1", None, None, StaffRole.finance, True)
MEMBER = AccessContext("user-1", "a", Role.member, None, False)
INSERT = text(
    "INSERT INTO core.rate_versions (starts_at, card, created_by, reason)"
    " VALUES (now() + interval '1 hour', '{}', 'staff-1', 'A test row') RETURNING id"
)


@pytest.fixture
def app(make_settings: Callable[..., Settings], database_urls: DatabaseUrls) -> FastAPI:
    return create_app(make_settings(database_url=database_urls.app))


def token_headers(**changes: object) -> dict[str, str]:
    return {"authorization": f"Bearer {sign(claims(**changes))}"}


def staff(role: str | None = "finance", mfa: bool = True) -> dict[str, str]:
    return token_headers(sub="staff-1", acc=None, role=None, staff=role, mfa=mfa)


def create(client: TestClient, **changes: object) -> Any:
    body = {"card": DEARER, "reason": "New email price"} | changes
    return client.post("/v1/admin/rates", json=body, headers=staff())


def versions(client: TestClient) -> Any:
    response = client.get("/v1/admin/rates", headers=staff())
    assert response.status_code == 200, response.text
    return response.json()


def public_card(client: TestClient) -> Any:
    response = client.get("/v1/rates", headers=token_headers())
    assert response.status_code == 200, response.text
    return response.json()


def in_an_hour() -> str:
    return (datetime.now(UTC) + timedelta(hours=1)).isoformat()


# Quotes


@pytest.mark.parametrize(
    ("counts", "credit"),
    [
        ((100, 10, 5, 0), 160),
        ((0, 0, 0, 6), 2),
        ((0, 0, 0, 5), 1),
        ((0, 0, 0, 1), 1),
        ((0, 0, 0, 0), 0),
    ],
)
def test_quote(counts: tuple[int, int, int, int], credit: int) -> None:
    assert quote(DEFAULT_CARD, "free", *counts) == credit


def test_a_plan_value_replaces_the_default_for_that_plan_only() -> None:
    card = RateCard.model_validate(
        CARD | {"plans": {"pro": {"mobile_phone": 3, "companies_per_credit": 10}}}
    )

    assert quote(card, "pro", 1, 1, 1, 10) == 1 + 3 + 2 + 1
    assert quote(card, "free", 1, 1, 1, 10) == 1 + 5 + 2 + 2


def test_a_plan_value_of_zero_replaces_the_default() -> None:
    card = RateCard.model_validate(CARD | {"plans": {"pro": {"email_record": 0}}})

    assert quote(card, "pro", 7, 0, 0, 0) == 0


amounts = st.integers(0, 100_000)
per_credit = st.integers(1, 100_000)
counts = st.lists(st.integers(0, 10**9), min_size=4, max_size=4)
partials = st.builds(
    PartialRateCard,
    email_record=st.none() | amounts,
    mobile_phone=st.none() | amounts,
    other_phone=st.none() | amounts,
    companies_per_credit=st.none() | per_credit,
)


@settings(database=None)
@given(
    email=amounts,
    mobile=amounts,
    other=amounts,
    companies=per_credit,
    partial=partials,
    plan=st.sampled_from(["free", "pro"]),
    base=counts,
    extra=counts,
)
def test_a_quote_is_never_negative_and_never_decreases(
    email: int,
    mobile: int,
    other: int,
    companies: int,
    partial: PartialRateCard,
    plan: str,
    base: list[int],
    extra: list[int],
) -> None:
    card = DEFAULT_CARD.model_copy(
        update={
            "email_record": email,
            "mobile_phone": mobile,
            "other_phone": other,
            "companies_per_credit": companies,
            "plans": {"pro": partial},
        }
    )
    low = quote(card, plan, *base)

    assert low >= 0
    for position in range(4):
        more = list(base)
        more[position] += extra[position]
        assert quote(card, plan, *more) >= low


@pytest.mark.parametrize("field", START)
@pytest.mark.parametrize("value", [-1, 100_001, 1.5, 2.0, "2", True, None])
def test_a_bad_value_is_refused(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        RateCard.model_validate(CARD | {field: value})
    if value is not None:  # None means "no plan value".
        with pytest.raises(ValidationError):
            PartialRateCard.model_validate({field: value})


@pytest.mark.parametrize("field", START)
def test_the_limits_are_accepted(field: str) -> None:
    low = 1 if field == "companies_per_credit" else 0

    for value in (low, 100_000):
        RateCard.model_validate(CARD | {field: value})


def test_zero_companies_per_credit_is_refused() -> None:
    with pytest.raises(ValidationError):
        RateCard.model_validate(CARD | {"companies_per_credit": 0})
    with pytest.raises(ValidationError):
        PartialRateCard.model_validate({"companies_per_credit": 0})


@pytest.mark.parametrize("name", ["free", "a", "pro_2-x", "a" * 40])
def test_a_good_plan_name_is_accepted(name: str) -> None:
    RateCard.model_validate(CARD | {"plans": {name: {}}})


@pytest.mark.parametrize("name", ["", "Pro", "2pro", "_a", "a b", "a" * 41, "a\n"])
def test_a_bad_plan_name_is_refused(name: str) -> None:
    with pytest.raises(ValidationError):
        RateCard.model_validate(CARD | {"plans": {name: {}}})


@pytest.mark.parametrize(
    "card", [CARD | {"extra": 1}, CARD | {"plans": {"pro": {"plans": {}}}}, START]
)
def test_unknown_and_missing_fields_are_refused(card: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RateCard.model_validate(card)


# Versions and the database


async def add_version(database: Database, start: str, card: str = "{}") -> int:
    async with database.session(FINANCE) as session:
        row_id = await session.scalar(
            text(
                "INSERT INTO core.rate_versions (starts_at, card, created_by, reason)"  # noqa: S608
                f" VALUES ({start}, :card, 'staff-1', 'A test row') RETURNING id"
            ),
            {"card": card},
        )
    assert isinstance(row_id, int)
    return row_id


async def test_the_migration_makes_the_first_version(database: Database) -> None:
    async with database.session(MEMBER) as session:
        version = await active(session)

    assert version.created_by == "system"
    assert RateCard.model_validate(version.card) == DEFAULT_CARD
    assert DEFAULT_CARD.model_dump() == CARD


async def test_a_future_version_is_active_only_after_its_start(database: Database) -> None:
    async with database.session(MEMBER) as session:
        first_id = (await active(session)).id
    later = await add_version(database, "now() + interval '1 hour'")
    now = datetime.now(UTC)

    async with database.session(MEMBER) as session:
        assert (await active(session)).id == first_id
        assert (await active(session, now)).id == first_id
        assert (await active(session, now + timedelta(hours=2))).id == later


async def test_a_quote_uses_the_new_price_only_after_the_start(database: Database) -> None:
    at = datetime.now(UTC) + timedelta(hours=1)
    await add_version(database, f"'{at.isoformat()}'", json.dumps(DEARER))

    async def price(when: datetime) -> int:
        async with database.session(MEMBER) as session:
            version = await active(session, when)
        return quote(RateCard.model_validate(version.card), "free", 100, 0, 0, 0)

    assert await price(at - timedelta(microseconds=1)) == 100
    assert await price(at) == 200


async def test_of_two_versions_with_one_start_time_the_newer_wins(database: Database) -> None:
    at = datetime.now(UTC) + timedelta(hours=1)
    await add_version(database, f"'{at.isoformat()}'")
    newer = await add_version(database, f"'{at.isoformat()}'")

    async with database.session(MEMBER) as session:
        assert (await active(session, at)).id == newer


@pytest.mark.parametrize("who", ["app", "owner", "superuser"])
async def test_no_one_can_update_or_truncate_versions(
    database_urls: DatabaseUrls, who: str
) -> None:
    url = getattr(database_urls, who)
    for statement in (
        "UPDATE core.rate_versions SET reason = 'changed'",
        "TRUNCATE core.rate_versions CASCADE",
    ):
        with pytest.raises(DBAPIError, match=r"append-only|permission denied"):
            await run_as(url, statement)


async def test_the_database_refuses_to_delete_a_started_version(
    database: Database, database_urls: DatabaseUrls
) -> None:
    with pytest.raises(DBAPIError, match="has started"):
        async with database.session(FINANCE) as session:
            await session.execute(text("DELETE FROM core.rate_versions"))
    with pytest.raises(DBAPIError, match="has started"):
        await run_as(database_urls.superuser, "DELETE FROM core.rate_versions")


async def test_the_database_refuses_a_start_in_the_past(database: Database) -> None:
    with pytest.raises(DBAPIError, match="check constraint"):
        await add_version(database, "now() - interval '1 second'")


async def test_only_staff_can_write_versions(database: Database) -> None:
    planned = await add_version(database, "now() + interval '1 hour'")
    remove = text("DELETE FROM core.rate_versions WHERE id = :id RETURNING id")

    with pytest.raises(DBAPIError, match="row-level security"):
        async with database.session(MEMBER) as session:
            await session.execute(INSERT)
    async with database.session(MEMBER) as session:
        assert (await session.execute(remove, {"id": planned})).all() == []
    async with database.session(FINANCE) as session:
        assert (await session.execute(remove, {"id": planned})).all() == [(planned,)]


# Routes


def test_a_user_reads_only_the_active_card(client: TestClient) -> None:
    assert create(client, starts_at=in_an_hour()).status_code == 201

    assert public_card(client) == CARD


def test_a_version_without_a_start_time_starts_now(client: TestClient) -> None:
    response = create(client)

    assert response.status_code == 201, response.text
    version = response.json()
    assert version["starts_at"] == version["created_at"]
    assert (version["created_by"], version["reason"]) == ("staff-1", "New email price")
    assert version["card"] == DEARER
    assert public_card(client) == DEARER
    assert versions(client)[0]["id"] == version["id"]
    assert len(versions(client)) == 2


def test_a_card_keeps_only_the_plan_values_that_are_set(client: TestClient) -> None:
    card = CARD | {"plans": {"pro": {"mobile_phone": 3}}}

    assert create(client, card=card).json()["card"] == card
    assert public_card(client) == card


def test_a_start_time_in_the_past_is_refused(client: TestClient) -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()

    response = create(client, starts_at=past)

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"starts_at"}
    assert len(versions(client)) == 1


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"starts_at": "2099-01-01T00:00:00"}, "starts_at"),
        ({"starts_at": "9999-12-31T23:59:59-12:00"}, "starts_at"),
        ({"reason": "four"}, "reason"),
        ({"reason": "   ab   "}, "reason"),
        ({"reason": "x" * 501}, "reason"),
        ({"reason": "abc\x00def"}, "reason"),
        ({"reason": None}, "reason"),
        ({"card": CARD | {"email_record": -1}}, "card.email_record"),
        ({"card": CARD | {"mobile_phone": 1.5}}, "card.mobile_phone"),
        ({"card": CARD | {"grace_days": 100_001}}, "card.grace_days"),
        ({"card": CARD | {"companies_per_credit": 0}}, "card.companies_per_credit"),
        ({"card": CARD | {"plans": {"pro": {"other_phone": -1}}}}, "card.plans.pro.other_phone"),
        ({"created_by": "someone"}, "created_by"),
    ],
)
def test_bad_requests_are_refused(client: TestClient, changes: dict[str, Any], field: str) -> None:
    response = create(client, **changes)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert set(response.json()["error"]["fields"]) == {field}
    assert len(versions(client)) == 1


def test_a_reason_of_5_characters_is_accepted(client: TestClient) -> None:
    assert create(client, reason="abcde").status_code == 201


def test_a_planned_version_can_be_deleted(client: TestClient) -> None:
    version = create(client, starts_at=in_an_hour()).json()
    path = f"/v1/admin/rates/{version['id']}"

    assert client.delete(path, headers=staff()).status_code == 204
    assert len(versions(client)) == 1
    again = client.delete(path, headers=staff())
    assert (again.status_code, again.json()["error"]["code"]) == (404, "not_found")


def test_a_started_version_cannot_be_deleted(client: TestClient) -> None:
    version = create(client).json()

    response = client.delete(f"/v1/admin/rates/{version['id']}", headers=staff())

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_started"
    assert len(versions(client)) == 2


@pytest.mark.parametrize(
    "hold",
    [
        # The audit log waits. The delete ran already.
        "SELECT pg_advisory_xact_lock(7266001)",
        # The delete waits.
        "SELECT id FROM core.rate_versions ORDER BY id DESC LIMIT 1 FOR UPDATE",
    ],
    ids=["audit-lock", "row-lock"],
)
def test_a_version_that_starts_during_the_delete_stays(
    client: TestClient, database_urls: DatabaseUrls, hold: str
) -> None:
    start = datetime.now(UTC) + timedelta(seconds=2)
    version = create(client, starts_at=start.isoformat()).json()
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    started = text("SELECT pg_sleep_until(CAST(:start AS timestamptz))")

    async def hold_until_the_start(delete: Callable[[], Any]) -> Any:
        engine = create_async_engine(database_urls.superuser)
        try:
            async with engine.connect() as blocker, engine.connect() as watcher:
                await blocker.execute(text(hold))
                request = asyncio.create_task(asyncio.to_thread(delete))
                async with asyncio.timeout(5):
                    while not await watcher.scalar(waiting):
                        # A new transaction reads new activity.
                        await watcher.rollback()
                        await asyncio.sleep(0.01)
                assert datetime.now(UTC) < start, "the request came too late for this test"
                await watcher.execute(started, {"start": start + timedelta(milliseconds=50)})
                await blocker.rollback()
                return await request
        finally:
            await engine.dispose()

    path = f"/v1/admin/rates/{version['id']}"
    response = asyncio.run(hold_until_the_start(lambda: client.delete(path, headers=staff())))

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "already_started"
    assert versions(client)[0]["id"] == version["id"]
    actions = asyncio.run(
        scalars(database_urls.superuser, text("SELECT action FROM core.audit_log ORDER BY id"))
    )
    assert actions == ["rate.create"]


@pytest.mark.parametrize("version_id", ["0", "x", str(2**63)])
def test_a_bad_version_id_is_refused(client: TestClient, version_id: str) -> None:
    response = client.delete(f"/v1/admin/rates/{version_id}", headers=staff())

    assert response.status_code == 422


def test_preview_compares_the_cards_and_writes_nothing(client: TestClient) -> None:
    body = {
        "card": CARD | {"plans": {"pro": {"email_record": 3}}},
        "plan": "pro",
        "emails": 100,
        "mobiles": 10,
        "other_phones": 5,
        "companies": 0,
    }

    response = client.post("/v1/admin/rates/preview", json=body, headers=staff())

    assert response.status_code == 200, response.text
    assert response.json() == {"active_credits": 160, "new_credits": 360}
    assert len(versions(client)) == 1
    assert public_card(client) == CARD


@pytest.mark.parametrize("value", [-1, 1.5, 10**9 + 1])
def test_preview_refuses_a_bad_count(client: TestClient, value: object) -> None:
    body = {"card": CARD, "emails": value, "mobiles": 0, "other_phones": 0, "companies": 0}

    response = client.post("/v1/admin/rates/preview", json=body, headers=staff())

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"emails"}


ADMIN_ROUTES = [
    ("GET", "/v1/admin/rates"),
    ("POST", "/v1/admin/rates"),
    ("POST", "/v1/admin/rates/preview"),
    ("DELETE", "/v1/admin/rates/1"),
]


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
@pytest.mark.parametrize(
    ("role", "mfa", "code"),
    [
        ("support", True, "forbidden"),
        ("operations", True, "forbidden"),
        (None, True, "forbidden"),
        ("finance", False, "mfa_required"),
    ],
)
def test_admin_routes_need_the_right_staff(
    client: TestClient, method: str, path: str, role: str | None, mfa: bool, code: str
) -> None:
    body = {"card": CARD, "reason": "New email price"}

    response = client.request(method, path, json=body, headers=staff(role, mfa))

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == code


def test_a_superadmin_can_read_the_versions(client: TestClient) -> None:
    assert client.get("/v1/admin/rates", headers=staff("superadmin")).status_code == 200


async def audit_rows(database: Database) -> list[Any]:
    async with database.session(FINANCE) as session:
        return list(await session.execute(text("SELECT * FROM core.audit_log ORDER BY id")))


def test_create_and_delete_write_one_audit_row_each(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    version = create(client, starts_at=in_an_hour()).json()
    client.delete(f"/v1/admin/rates/{version['id']}", headers=staff())

    async def read() -> list[Any]:
        database = Database(database_urls.app)
        try:
            return await audit_rows(database)
        finally:
            await database.dispose()

    created, deleted = asyncio.run(read())
    target = f"rate_version:{version['id']}"
    assert (created.action, created.target) == ("rate.create", target)
    assert (created.actor_id, created.staff_role) == ("staff-1", "finance")
    assert (created.before, created.reason) == (None, "New email price")
    assert created.after["card"] == DEARER
    assert (deleted.action, deleted.target) == ("rate.delete", target)
    assert deleted.after is None
    assert deleted.before == created.after
