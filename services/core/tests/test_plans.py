"""Plans, packs, account settings and the staff changes of credits."""

import asyncio
import copy
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import DatabaseUrls, claims, run_as, scalars, sign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.credits import changes
from prooflead.credits.changes import request_change, run_due
from prooflead.credits.models import ChangeIn, ChangeOut
from prooflead.credits.service import balance, hold
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.plans.models import Catalog, PlanVersionCreate
from prooflead.plans.service import active_catalog, active_plan, create_version, plan_at_least

MEMBER = AccessContext("user-1", "a", Role.member, None, False)
FINANCE = AccessContext("staff-1", None, None, StaffRole.finance, True)
ACCOUNT = "/v1/admin/accounts/a"
CHANGES = "/v1/admin/credit-changes"
HOLDS = "/v1/admin/credit-holds"


@pytest.fixture
def app(make_settings: Callable[..., Settings], database_urls: DatabaseUrls) -> FastAPI:
    return create_app(make_settings(database_url=database_urls.app))


@pytest.fixture
async def many(database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    """More than one connection, so that transactions run at the same time."""
    one = Database(database_urls.app, pool_size=10, max_overflow=0)
    yield one
    await one.dispose()


def user(role: str = "member", sub: str = "user-1", acc: str = "a") -> dict[str, str]:
    return {"authorization": f"Bearer {sign(claims(sub=sub, acc=acc, role=role))}"}


def staff(role: str = "superadmin", sub: str = "staff-1", **changes: object) -> dict[str, str]:
    token = claims(
        **({"sub": sub, "acc": None, "role": None, "staff": role, "mfa": True} | changes)
    )
    return {"authorization": f"Bearer {sign(token)}"}


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def catalog(client: TestClient) -> Any:
    response = client.get("/v1/plans", headers=user())
    assert response.status_code == 200, response.text
    return response.json()


def add_version(client: TestClient, body: Any, **changes: object) -> Any:
    body = {"catalog": body, "reason": "New plans"} | changes
    return client.post("/v1/admin/plans", json=body, headers=staff("finance"))


def with_plan(base: Any, key: str) -> Any:
    found = copy.deepcopy(base)
    found["plans"].append(found["plans"][-1] | {"key": key})
    return found


async def audit(urls: DatabaseUrls, column: str = "action") -> list[object]:
    return await scalars(urls.superuser, text(f"SELECT {column} FROM core.audit_log ORDER BY id"))  # noqa: S608


# Plans


async def test_the_first_version_has_test_values(
    database: Database, database_urls: DatabaseUrls
) -> None:
    async with database.session(MEMBER) as session:
        found = await active_catalog(session)
        assert (await active_plan(session, "a")).key == "free"

    assert [plan.key for plan in found.plans] == ["free", "starter", "growth"]
    reasons = await scalars(database_urls.superuser, text("SELECT reason FROM core.plan_versions"))
    assert "TEST VALUES" in str(reasons[0])


async def test_the_order_of_the_plans_decides(database: Database) -> None:
    async with database.session(MEMBER) as session:
        plans = (await active_catalog(session)).plans

    for have, need, answer in (
        ("free", None, True),
        ("free", "free", True),
        ("free", "starter", False),
        ("starter", "starter", True),
        ("starter", "growth", False),
        ("growth", "starter", True),
        ("lost", "starter", False),
        ("lost", "free", True),
        ("growth", "lost", False),
    ):
        assert plan_at_least(plans, have, need) is answer, (have, need)


def test_a_new_version_and_a_planned_version(client: TestClient) -> None:
    first = catalog(client)
    changed = copy.deepcopy(first)
    changed["packs"] = []
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    planned = add_version(client, changed, starts_at=later)
    assert planned.status_code == 201, planned.text
    assert catalog(client) == first
    path = f"/v1/admin/plans/{planned.json()['id']}"
    assert client.delete(path, headers=staff("finance")).status_code == 204
    assert code(client.delete(path, headers=staff("finance"))) == (404, "not_found")

    started = add_version(client, changed).json()
    assert catalog(client) == changed
    path = f"/v1/admin/plans/{started['id']}"
    assert code(client.delete(path, headers=staff("finance"))) == (409, "already_started")
    assert len(client.get("/v1/admin/plans", headers=staff("finance")).json()["rows"]) == 2


def test_a_plan_never_goes_away(client: TestClient) -> None:
    first = catalog(client)
    short = first | {"plans": first["plans"][:2]}
    assert add_version(client, short).status_code == 422
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert add_version(client, first, starts_at=later).status_code == 201
    # The planned version would remove the new plan.
    assert add_version(client, with_plan(first, "max")).status_code == 422
    last = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    assert add_version(client, with_plan(first, "max"), starts_at=last).status_code == 201


async def test_the_last_new_version_is_active(many: Database) -> None:
    async def add(session: AsyncSession, name: str) -> None:
        body = (await active_catalog(session)).model_copy(deep=True)
        body.packs[0].name = name
        version = PlanVersionCreate(catalog=body, reason="New plans")
        await create_version(session, FINANCE, version)

    async with many.session(FINANCE) as first:
        # This transaction starts first and writes last.
        await first.execute(text("SELECT 1"))
        async with many.session(FINANCE) as second:
            await add(second, "second")
        await add(first, "first")
    async with many.session(MEMBER) as session:
        assert (await active_catalog(session)).packs[0].name == "first"


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body["plans"].reverse(),
        lambda body: body["plans"].append(body["plans"][1]),
        lambda body: body["plans"][1]["month"].update(inr=0),
        lambda body: body["plans"][1]["month"].update(usd=9.5),
        lambda body: body["plans"][0]["month"].update(usd=1),
        lambda body: body["plans"][1].update(monthly_credits=-1),
        lambda body: body["packs"][0].update(credits=0),
        lambda body: body["packs"][0]["price"].pop("inr"),
        lambda body: body.update(plans=[]),
    ],
)
async def test_a_bad_catalog_is_refused(database: Database, change: Callable[[Any], None]) -> None:
    async with database.session(MEMBER) as session:
        body = (await active_catalog(session)).model_dump()
    change(body)
    with pytest.raises(ValidationError):
        Catalog.model_validate(body)


@pytest.mark.parametrize("who", ["app", "owner", "superuser"])
async def test_no_one_can_change_a_plan_version(database_urls: DatabaseUrls, who: str) -> None:
    for statement in (
        "UPDATE core.plan_versions SET reason = 'changed'",
        "TRUNCATE core.plan_versions CASCADE",
    ):
        with pytest.raises(DBAPIError, match=r"append-only|permission denied"):
            await run_as(getattr(database_urls, who), statement)
    with pytest.raises(DBAPIError, match="has started"):
        await run_as(database_urls.superuser, "DELETE FROM core.plan_versions")


# Accounts


async def test_staff_change_an_account(client: TestClient, database_urls: DatabaseUrls) -> None:
    def change(**values: object) -> Any:
        body = {"reason": "Checked the company"} | values
        return client.patch(ACCOUNT, json=body, headers=staff())

    first = change(status="approved", plan="growth").json()
    assert first["approved_at"] is not None
    assert first | {"approved_at": None} == {
        "account_id": "a",
        "status": "approved",
        "approved_at": None,
        "plan": "growth",
        "daily_export_limit": None,
    }
    assert change(daily_export_limit=50).json() == first | {"daily_export_limit": 50}
    assert change(status="suspended").json()["plan"] == "growth"
    assert change(daily_export_limit=None).json()["daily_export_limit"] is None
    assert change(plan="growth").status_code == 200
    assert change(plan="lost").status_code == 422
    assert change(status="unknown").status_code == 422
    # The request without a change has no audit row.
    assert await audit(database_urls) == ["account.update"] * 4


@pytest.mark.parametrize(
    ("method", "path", "role"),
    [
        ("PATCH", ACCOUNT, "finance"),
        ("POST", f"{ACCOUNT}/credits", "support"),
        ("GET", CHANGES, "operations"),
        ("POST", f"{CHANGES}/1/approve", "finance"),
        ("POST", f"{CHANGES}/1/cancel", "support"),
        ("GET", HOLDS, "support"),
        ("POST", f"{HOLDS}/00000000-0000-0000-0000-000000000000/release", "operations"),
        ("GET", "/v1/admin/plans", "support"),
        ("POST", "/v1/admin/plans", "operations"),
        ("DELETE", "/v1/admin/plans/1", "compliance"),
    ],
)
def test_staff_routes_need_the_right_staff(
    client: TestClient, method: str, path: str, role: str
) -> None:
    assert code(client.request(method, path, json={}, headers=staff(role))) == (403, "forbidden")
    assert code(client.request(method, path, json={}, headers=user("owner"))) == (403, "forbidden")
    no_mfa = staff("superadmin", mfa=False)
    assert code(client.request(method, path, json={}, headers=no_mfa)) == (403, "mfa_required")


# Credit changes of staff


def request(client: TestClient, credits: object, key: str = "k", **changes: Any) -> Any:
    who = changes.pop("who", None) or staff()
    body = {"credits": credits, "reason": "Paid by bank transfer", "key": key} | changes
    return client.post(f"{ACCOUNT}/credits", json=body, headers=who)


def total(client: TestClient) -> int:
    response = client.get("/v1/credits", headers=user())
    assert response.status_code == 200, response.text
    found: int = response.json()["total"]
    return found


async def test_a_small_change_applies_at_once(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    first = request(client, 10_000, who=staff("finance"))
    assert (first.status_code, first.json()["status"]) == (201, "applied"), first.text
    assert request(client, 10_000, who=staff("finance")).json() == first.json()
    assert code(request(client, 9_999, who=staff("finance"))) == (409, "key_reused")
    assert total(client) == 10_025
    assert await audit(database_urls) == ["credits.apply"]
    assert await audit(database_urls, "reason") == ["Paid by bank transfer"]


def test_a_removal_above_the_credits_is_refused(client: TestClient) -> None:
    assert request(client, -20, "k1").json()["status"] == "applied"
    assert code(request(client, -6, "k2")) == (402, "not_enough_credits")
    assert total(client) == 5


async def test_small_changes_together_need_a_second_person(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    def status(credits: int, key: str, account: str = "a", sub: str = "staff-1") -> str:
        body = {"credits": credits, "reason": "Paid by bank transfer", "key": key}
        path = f"/v1/admin/accounts/{account}/credits"
        response = client.post(path, json=body, headers=staff("finance", sub=sub))
        assert response.status_code == 201, response.text
        found: str = response.json()["status"]
        return found

    assert status(6_000, "k1") == "applied"
    assert status(-3_000, "k2") == "applied"
    # 9,000 for the account and for the person. A removal counts too.
    assert status(1_001, "k3") == "waiting"
    assert status(1_001, "k4", "b") == "waiting"
    assert status(1_001, "k5", "a", "staff-2") == "waiting"
    assert status(10_000, "k6", "b", "staff-2") == "applied"
    # A waiting change does not count.
    assert status(1_000, "k7") == "applied"

    # A change with a second person does not count for the person who approves.
    waiting = client.get(f"{CHANGES}?waiting=true", headers=staff()).json()["rows"]
    path = f"{CHANGES}/{waiting[-1]['id']}/approve"
    assert client.post(path, headers=staff(sub="staff-3")).json()["status"] == "applied"
    assert status(10_000, "k8", "c", "staff-3") == "applied"

    await make_old(database_urls, 24.1)
    assert status(10_000, "k9") == "applied"


@pytest.mark.parametrize("accounts", [["a"] * 6, ["a", "b", "c", "d", "e", "f"]])
async def test_parallel_changes_cannot_pass_the_sum(many: Database, accounts: list[str]) -> None:
    async def add(number: int, account: str) -> str:
        body = ChangeIn(credits=4_000, reason="Paid by bank transfer", key=f"k{number}")
        async with many.session(FINANCE) as session:
            return (await request_change(session, FINANCE, account, body)).status

    found = await asyncio.gather(*(add(*item) for item in enumerate(accounts)))
    assert sorted(found) == ["applied"] * 2 + ["waiting"] * 4


async def test_the_database_counts_the_sum(
    client: TestClient, database: Database, database_urls: DatabaseUrls
) -> None:
    request(client, 9_000, "k1")
    request(client, 2_000, "k2")
    decide = text(
        "UPDATE core.credit_changes SET status = 'applied', decided_by = requested_by,"
        " decided_at = now() - interval '2 days',"
        " ledger_id = (SELECT max(id) FROM core.credit_ledger) WHERE key = 'k2'"
    )
    with pytest.raises(DBAPIError, match="second_person"):
        async with database.session(FINANCE) as session:
            await session.execute(decide)
    for change in ("status = 'waiting', decided_by = NULL, decided_at = NULL, ledger_id = NULL",):
        with pytest.raises(DBAPIError, match="decided"):
            async with database.session(FINANCE) as session:
                await session.execute(
                    text(f"UPDATE core.credit_changes SET {change} WHERE key = 'k1'")  # noqa: S608
                )


@pytest.mark.parametrize("credits", [0, 1.5, "5", 10**9 + 1, None])
def test_a_bad_credit_change_is_refused(client: TestClient, credits: object) -> None:
    assert request(client, credits).status_code == 422
    assert request(client, 5, reason="no").status_code == 422


async def test_a_large_change_waits_for_a_second_person(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    waiting = request(client, 10_001).json()
    assert (waiting["status"], waiting["apply_after"]) == ("waiting", None)
    assert total(client) == 25
    path = f"{CHANGES}/{waiting['id']}/approve"

    assert code(client.post(path, headers=staff())) == (403, "second_person")
    done = client.post(path, headers=staff(sub="staff-2")).json()
    assert (done["status"], done["decided_by"]) == ("applied", "staff-2")
    assert total(client) == 10_026
    assert code(client.post(path, headers=staff(sub="staff-3"))) == (409, "already_decided")
    assert await audit(database_urls) == ["credits.request", "credits.apply"]
    assert await audit(database_urls, "actor_id") == ["staff-1", "staff-2"]
    listed = client.get(CHANGES, headers=staff("finance")).json()
    assert [change["id"] for change in listed["rows"]] == [waiting["id"]]


async def test_a_waiting_change_can_be_cancelled(
    client: TestClient, database_urls: DatabaseUrls
) -> None:
    waiting = request(client, 20_000).json()
    path = f"{CHANGES}/{waiting['id']}"
    assert client.post(f"{path}/cancel", headers=staff()).json()["status"] == "cancelled"
    assert code(client.post(f"{path}/approve", headers=staff(sub="staff-2")))[0] == 409
    assert total(client) == 25
    assert await audit(database_urls) == ["credits.request", "credits.cancel"]


async def make_old(urls: DatabaseUrls, hours: float) -> None:
    await run_as(
        urls.superuser,
        "SET session_replication_role = replica",
        "UPDATE core.credit_changes SET"  # noqa: S608 - a number of the test
        f" created_at = created_at - interval '{hours} hours',"
        f" decided_at = decided_at - interval '{hours} hours',"
        f" apply_after = apply_after - interval '{hours} hours'",
    )


async def test_the_change_of_the_only_superadmin_waits_24_hours(
    client: TestClient, many: Database, database_urls: DatabaseUrls
) -> None:
    database = many  # Two runs of the worker need two connections.
    waiting = request(client, 20_000, who=staff(sole=True)).json()
    begin, end = (datetime.fromisoformat(waiting[name]) for name in ("created_at", "apply_after"))
    assert end - begin == timedelta(hours=24)

    await make_old(database_urls, 23.9)
    await run_due(database)
    async with database.session(FINANCE) as session:
        assert (await balance(session, "a")).total == 25

    await make_old(database_urls, 0.2)
    await asyncio.gather(run_due(database), run_due(database))
    async with database.session(FINANCE) as session:
        assert (await balance(session, "a")).total == 20_025
    assert await audit(database_urls, "actor_id") == ["staff-1", "system:worker"]


async def test_only_a_sole_superadmin_gets_the_delay(
    client: TestClient, database: Database, database_urls: DatabaseUrls
) -> None:
    # Without the claim, the number of superadmins is not known. Then no time is enough.
    assert request(client, 20_000).json()["apply_after"] is None
    # The superadmin is the second person for finance.
    one = staff("finance", sub="staff-5", sole=True)
    assert request(client, 20_000, "k2", who=one).json()["apply_after"] is None

    await make_old(database_urls, 1000)
    await run_due(database)
    async with database.session(FINANCE) as session:
        assert (await balance(session, "a")).total == 25


async def test_a_late_removal_that_is_not_possible_fails(
    client: TestClient, database: Database, database_urls: DatabaseUrls
) -> None:
    assert request(client, -20_000, who=staff(sole=True)).json()["status"] == "waiting"
    await make_old(database_urls, 25)

    await run_due(database)
    await run_due(database)

    assert client.get(CHANGES, headers=staff("finance")).json()["rows"][0]["status"] == "failed"
    assert await audit(database_urls) == ["credits.request", "credits.fail"]


@pytest.mark.parametrize(
    ("decided_by", "sole"),
    [("staff-1", True), ("system:worker", True), ("system:worker", False)],
    ids=["same-person", "worker-too-early", "worker-without-a-delay"],
)
async def test_the_database_needs_the_second_person(
    client: TestClient, database: Database, decided_by: str, sole: bool
) -> None:
    request(client, 5, "small")
    request(client, 20_000, "large", who=staff(sole=sole))
    decide = text(
        "UPDATE core.credit_changes SET status = 'applied', decided_by = :by, decided_at = now(),"
        " ledger_id = (SELECT max(id) FROM core.credit_ledger) WHERE key = 'large'"
    )
    with pytest.raises(DBAPIError, match="second_person"):
        async with database.session(FINANCE) as session:
            await session.execute(decide, {"by": decided_by})


async def test_the_delay_stops_when_a_second_superadmin_comes(
    client: TestClient, database: Database, database_urls: DatabaseUrls
) -> None:
    sole = staff(sole=True)
    request(client, 20_000, who=sole)

    def delay(who: dict[str, str]) -> object:
        return client.get(CHANGES, headers=who).json()["rows"][0]["apply_after"]

    assert delay(sole) is not None
    assert delay(staff("finance", sub="staff-5")) is not None
    # The requester is not alone now.
    assert delay(staff()) is None
    await make_old(database_urls, 25)
    assert await run_due(database) == 0
    assert await audit(database_urls) == ["credits.request", "credits.stop_delay"]

    # A different person asks, and says that nobody else is there.
    request(client, 20_000, "k2", who=sole)
    assert delay(staff(sub="staff-2", sole=True)) is None


async def test_one_bad_change_does_not_stop_the_others(
    client: TestClient,
    database: Database,
    database_urls: DatabaseUrls,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for number in range(3):
        request(client, 20_000 + number, f"k{number}", who=staff(sole=True))
    await make_old(database_urls, 25)
    real = changes._apply

    async def apply(session: AsyncSession, change: ChangeOut) -> int:
        row = await real(session, change)
        if change.credits == 20_001:
            raise RuntimeError
        return row

    monkeypatch.setattr(changes, "_apply", apply)
    assert await run_due(database) == 2
    rows = client.get(CHANGES, headers=staff("finance")).json()["rows"]
    assert [row["status"] for row in rows] == ["applied", "waiting", "applied"]
    assert total(client) == 40_027


def test_the_changes_and_the_versions_have_pages(client: TestClient) -> None:
    for number in range(3):
        request(client, 1, f"k{number}")
        assert add_version(client, catalog(client)).status_code == 201
    for path, count in ((CHANGES, 3), ("/v1/admin/plans", 4)):
        first = client.get(f"{path}?limit=2", headers=staff("finance")).json()
        after = f"{path}?limit=2&before={first['next_before']}"
        second = client.get(after, headers=staff("finance")).json()
        ids = [row["id"] for row in first["rows"] + second["rows"]]
        assert len(ids) == count
        assert ids == sorted(ids, reverse=True)
        assert second["next_before"] is None


async def test_staff_release_an_old_hold(
    client: TestClient, database: Database, database_urls: DatabaseUrls
) -> None:
    async with database.session(MEMBER) as session:
        held = await hold(session, "a", 20, "h", "user-1")
    path, body = f"{HOLDS}/{held}/release", {"reason": "The export stopped"}
    assert client.get(HOLDS, headers=staff()).json() == {"rows": [], "next_after": None}
    # An export can still use this hold.
    assert code(client.post(path, json=body, headers=staff())) == (409, "hold_in_use")

    await run_as(
        database_urls.superuser,
        "SET session_replication_role = replica",
        "UPDATE core.credit_holds SET created_at = created_at - interval '25 hours'",
    )
    (row,) = client.get(HOLDS, headers=staff("finance")).json()["rows"]
    assert (row["id"], row["account_id"], row["credits"], row["used"]) == (str(held), "a", 20, 0)
    assert client.post(path, json={}, headers=staff()).status_code == 422
    assert client.post(path, json=body, headers=staff()).status_code == 204
    assert code(client.post(path, json=body, headers=staff())) == (409, "hold_closed")
    assert client.get("/v1/credits", headers=user()).json()["available"] == 25
    assert await audit(database_urls) == ["credits.release_hold"]


# Routes of the customer


def test_a_member_sees_the_balance_and_the_own_limit(client: TestClient) -> None:
    path = "/v1/credits/limits/user-1"
    assert client.put(path, json={"credits": 7}, headers=user("owner")).json() == {
        "user_id": "user-1",
        "credits": 7,
    }

    assert client.get("/v1/credits", headers=user()).json() == {
        "total": 25,
        "held": 0,
        "available": 25,
        "next_expiry": None,
        "limit": 7,
        "used": 0,
    }
    assert client.get("/v1/credits", headers=user(sub="user-2")).json()["limit"] is None
    assert client.get("/v1/credits", headers=user(acc="b")).json()["limit"] is None
    assert client.put(path, json={"credits": None}, headers=user("owner")).status_code == 200
    assert client.get("/v1/credits", headers=user()).json()["limit"] is None


@pytest.mark.parametrize("role", ["admin", "member", "billing"])
def test_only_the_owner_sets_a_limit(client: TestClient, role: str) -> None:
    path = "/v1/credits/limits/user-1"
    assert code(client.put(path, json={"credits": 7}, headers=user(role))) == (403, "forbidden")
    assert client.put(path, json={"credits": -1}, headers=user("owner")).status_code == 422


def test_the_ledger_has_pages(client: TestClient) -> None:
    for number in range(4):
        assert request(client, 10, f"k{number}").status_code == 201
    first = client.get("/v1/credits/ledger?limit=3", headers=user("billing")).json()
    second = client.get(
        f"/v1/credits/ledger?limit=3&before={first['next_before']}", headers=user("billing")
    ).json()

    assert [row["balance_after"] for row in first["rows"]] == [65, 55, 45]
    assert [row["balance_after"] for row in second["rows"]] == [35, 25]
    assert second["next_before"] is None
    assert set(first["rows"][0]) == {
        "id",
        "kind",
        "source",
        "credits",
        "balance_after",
        "user_id",
        "ends_at",
        "created_at",
    }
    assert code(client.get("/v1/credits/ledger", headers=user())) == (403, "forbidden")
    assert client.get("/v1/credits/ledger", headers=user("owner", acc="b")).json()["rows"] == []


def test_a_staff_member_of_an_account_sees_only_that_account(client: TestClient) -> None:
    request(client, 10)
    token = claims(sub="staff-1", acc="b", role="owner", staff="superadmin", mfa=True)
    both = {"authorization": f"Bearer {sign(token)}"}
    assert client.get("/v1/credits/ledger", headers=both).json()["rows"] == []


def test_staff_read_the_settings_of_the_accounts(client: TestClient) -> None:
    patch = {"status": "approved", "daily_export_limit": 7, "reason": "A good customer"}
    assert client.patch(ACCOUNT, json=patch, headers=staff()).status_code == 200
    path = "/v1/admin/accounts?account=new&account=a"
    answer = client.get(path, headers=staff("finance"))
    assert answer.status_code == 200, answer.text
    first, second = answer.json()
    assert first == {
        "account_id": "new",
        "status": "pending",
        "approved_at": None,
        "plan": "free",
        "daily_export_limit": None,
    }
    assert (second["account_id"], second["status"]) == ("a", "approved")
    assert second["daily_export_limit"] == 7
    # Support reads the settings for the customer page, and cannot change them.
    assert client.get(path, headers=staff("support")).status_code == 200
    assert code(client.patch(ACCOUNT, json=patch, headers=staff("support"))) == (403, "forbidden")
    assert code(client.get(path, headers=staff("operations"))) == (403, "forbidden")
    assert client.get("/v1/admin/accounts", headers=staff()).status_code == 422


def test_an_owner_reads_the_limits_of_the_members(client: TestClient) -> None:
    owner = user("owner", "owner-1")
    for name, credits in (("user-1", 5), ("user-2", 9), ("user-1", None)):
        path = f"/v1/credits/limits/{name}"
        assert client.put(path, json={"credits": credits}, headers=owner).status_code == 200
    answer = client.get("/v1/credits/limits", headers=owner)
    assert answer.json() == [{"user_id": "user-2", "credits": 9}]
    assert client.get("/v1/credits/limits", headers=user("owner", acc="b")).json() == []
    assert code(client.get("/v1/credits/limits", headers=user())) == (403, "forbidden")
