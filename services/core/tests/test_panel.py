"""The staff panel: one customer, the jobs, the overview, and the view as a customer."""

import asyncio
import time
import uuid
from typing import Any

import pytest
import test_credits
import test_delivery
import test_load
from conftest import run_as
from sqlalchemy import text
from test_delivery import GOOD, Api

from prooflead.auth import VIEW_READS
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.jobs import WORKER, Job, Queue, enqueue
from prooflead.panel import overview

kit = test_load.kit
clock = test_credits.clock
api = test_delivery.api
paid = test_delivery.paid

CUSTOMER = "/v1/admin/accounts/a"
JOBS = "/v1/admin/jobs"
REBUILD = "/v1/admin/search/rebuild"
OVERVIEW = "/v1/admin/overview"
VIEW = f"{CUSTOMER}/view"
WHY = {"reason": "The customer asked for help"}


def staff(role: str = "superadmin", sub: str = "staff-1", mfa: bool = True) -> dict[str, Any]:
    return {"sub": sub, "acc": None, "role": None, "staff": role, "mfa": mfa}


def viewer(sub: str = "staff-1", acc: str = "a") -> dict[str, Any]:
    """The token of the web app for a staff member who views an account."""
    return {"sub": sub, "acc": acc, "role": "owner", "staff": None, "mfa": True, "view": True}


async def call(api: Api, method: str, path: str, body: Any = None, **who: Any) -> Any:
    headers = {"authorization": f"Bearer {test_delivery.sign(test_delivery.claims(**who))}"}
    return await api.http.request(method, path, json=body, headers=headers)


async def status(api: Api, method: str, path: str, body: Any = None, **who: Any) -> int:
    return int((await call(api, method, path, body, **who)).status_code)


async def actions(api: Api) -> list[str]:
    return [row["action"] for row in await api.kit.all("SELECT action FROM core.audit_log")]


@pytest.fixture(autouse=True)
async def no_open_view(api: Api) -> None:
    await run_as(api.kit.urls.superuser, "TRUNCATE core.view_sessions")


@pytest.fixture
async def empty_queue(api: Api) -> None:
    await run_as(api.kit.urls.superuser, "TRUNCATE core.jobs CASCADE")


# Who can do what


ALL = ["superadmin", "support", "operations", "finance", "compliance"]


@pytest.mark.parametrize(
    ("method", "path", "body", "good"),
    [
        ("GET", CUSTOMER, None, ["superadmin", "support", "finance"]),
        ("GET", "/v1/admin/accounts?account=a", None, ["superadmin", "support", "finance"]),
        ("GET", JOBS, None, ["superadmin", "operations"]),
        ("GET", OVERVIEW, None, ALL),
        ("POST", VIEW, WHY, ["superadmin", "support"]),
        # Support cannot change credits or a plan.
        (
            "POST",
            f"{CUSTOMER}/credits",
            {"credits": 5, "key": "one", **WHY},
            ["superadmin", "finance"],
        ),
        ("PATCH", CUSTOMER, {"plan": "growth", **WHY}, ["superadmin"]),
    ],
)
async def test_each_role_has_only_its_rights(
    api: Api, method: str, path: str, body: Any, good: list[str]
) -> None:
    for role in ALL:
        found = await status(api, method, path, body, **staff(role))
        assert (found < 300) is (role in good), (role, found)
        if role not in good:
            assert found == 403
    assert await status(api, method, path, body, **staff(good[0], mfa=False)) == 403
    assert await status(api, method, path, body, role="owner") == 403


# One customer


async def test_one_customer(paid: Api) -> None:
    await paid.kit.load(GOOD)
    await paid.reveal(await paid.one())
    found = (await call(paid, "GET", CUSTOMER, **staff())).json()
    assert (found["account"]["plan"], found["account"]["status"]) == ("starter", "approved")
    [cost] = await paid.charges()
    assert found["used_30_days"] == cost > 0
    assert found["credits"]["total"] == found["credits"]["available"] > 0
    assert found["last_use"] is not None
    assert (found["exports"], found["payments"]) == ([], [])
    # No contact value of the customer is in the answer.
    assert GOOD["primary_email"] not in str(found)
    # Support does not see the payments.
    assert (await call(paid, "GET", CUSTOMER, **staff("support"))).json()["payments"] is None


async def test_a_customer_without_settings(api: Api) -> None:
    found = (await call(api, "GET", "/v1/admin/accounts/new", **staff())).json()
    assert (found["account"]["plan"], found["account"]["status"]) == ("free", "pending")
    # The page of the staff adds no free credits.
    assert found["credits"] == {"total": 0, "held": 0, "available": 0}
    assert await api.kit.all("SELECT id FROM core.credit_ledger") == []


# Jobs


async def add_failed(api: Api, kind: str, payload: dict[str, str], key: str | None = None) -> int:
    async with api.kit.database.session(WORKER) as session:
        job = await enqueue(session, kind, payload, unique=key)
        await session.execute(
            text(
                "UPDATE core.jobs SET status = 'failed', error = 'OSError', finished_at = now()"
                " WHERE id = :id"
            ),
            {"id": job},
        )
    return job


async def test_the_list_of_jobs(api: Api, empty_queue: None) -> None:
    batch = str(uuid.uuid4())
    first = await add_failed(api, "import_run", {"batch": batch})
    second = await add_failed(api, "search_rebuild", {"entity": "person"}, "person")
    async with api.kit.database.session(WORKER) as session:
        third = await enqueue(session, "export_run", {"export": batch})
    page = (await call(api, "GET", f"{JOBS}?limit=2", **staff("operations"))).json()
    assert [row["id"] for row in page["rows"]] == [third, second]
    rest = (await call(api, "GET", f"{JOBS}?before={page['next_before']}", **staff())).json()
    assert ([row["id"] for row in rest["rows"]], rest["next_before"]) == ([first], None)
    assert (rest["rows"][0]["target"], rest["rows"][0]["error"]) == (batch, "OSError")
    failed = (await call(api, "GET", f"{JOBS}?status=failed", **staff())).json()["rows"]
    # An import starts again from its own page, because it has a state of its own.
    assert [(row["id"], row["can_restart"]) for row in failed] == [(second, True), (first, False)]


async def test_a_job_starts_again_one_time(api: Api, empty_queue: None) -> None:
    job = await add_failed(api, "search_rebuild", {"entity": "person"}, "person")
    path = f"{JOBS}/{job}/restart"
    answers = await asyncio.gather(*(call(api, "POST", path, WHY, **staff()) for _ in range(4)))
    assert sorted(answer.status_code for answer in answers) == [201, 409, 409, 409]
    seen: list[int] = []

    async def handler(one: Job) -> None:
        seen.append(one.id)

    queue = Queue(api.kit.database, {"search_rebuild": handler})
    while await queue.run_one():
        pass
    assert len(seen) == 1
    # Also after the new job ended, the old one does not start again.
    assert await status(api, "POST", path, WHY, **staff()) == 409
    assert await actions(api) == ["job.restart"]


async def test_which_jobs_cannot_start_again(api: Api, empty_queue: None) -> None:
    load = await add_failed(api, "import_run", {"batch": str(uuid.uuid4())})
    async with api.kit.database.session(WORKER) as session:
        waits = await enqueue(session, "search_rebuild", {"entity": "person"}, unique="person")
    for job, code in ((load, 409), (waits, 409), (10**12, 404)):
        assert await status(api, "POST", f"{JOBS}/{job}/restart", WHY, **staff()) == code
    assert await status(api, "POST", f"{JOBS}/{load}/restart", WHY, **staff("finance")) == 403
    assert await status(api, "POST", f"{JOBS}/{load}/restart", {}, **staff()) == 422
    assert await actions(api) == []


async def test_a_rebuild_of_the_index(api: Api, empty_queue: None) -> None:
    body = {"entity": "person", **WHY}
    # Without a search server, the job would never run.
    assert await status(api, "POST", REBUILD, body, **staff()) == 503
    api.app.state.search = object()
    try:
        first = (await call(api, "POST", REBUILD, body, **staff("operations"))).json()
        second = (await call(api, "POST", REBUILD, body, **staff())).json()
        assert await status(api, "POST", REBUILD, body, **staff("support")) == 403
    finally:
        api.app.state.search = None
    assert first == second
    assert len(await api.kit.all("SELECT id FROM core.jobs")) == 1
    assert await actions(api) == ["search.rebuild", "search.rebuild"]


# The overview


async def test_the_overview_has_the_parts_of_the_role(api: Api, empty_queue: None) -> None:
    await add_failed(api, "import_run", {"batch": str(uuid.uuid4())})
    parts = {
        "superadmin": {"money", "customers", "system"},
        "finance": {"money", "customers"},
        "support": {"customers"},
        "operations": {"system"},
        "compliance": set(),
    }
    for role, wanted in parts.items():
        found = (await call(api, "GET", OVERVIEW, **staff(role))).json()
        assert {name for name, part in found.items() if part is not None} == wanted
    system = (await call(api, "GET", OVERVIEW, **staff("operations"))).json()["system"]
    assert (system["jobs_failed"], system["jobs_waiting"]) == (1, 0)


async def test_the_overview_counts_the_use(paid: Api) -> None:
    await paid.kit.load(GOOD)
    await paid.reveal(await paid.one())
    found = (await call(paid, "GET", OVERVIEW, **staff())).json()
    assert found["customers"]["active"] == 1
    assert found["customers"]["credits_used"] == (await paid.charges())[0]
    assert found["money"]["revenue"] == []


async def test_the_overview_is_fast(api: Api) -> None:
    """100,000 rows of the ledger, and less than 300 ms."""
    await run_as(
        api.kit.urls.superuser,
        "ALTER TABLE core.credit_ledger DISABLE TRIGGER USER",
        "INSERT INTO core.credit_ledger (account_id, kind, credits, balance_after, key,"
        " request_hash, user_id, created_at)"
        " SELECT 'account-' || n % 500, 'charge', -1, 0, 'k' || n, '\\x00', 'u',"
        " now() - n * interval '30 seconds' FROM generate_series(1, 100000) n",
        "ALTER TABLE core.credit_ledger ENABLE TRIGGER USER",
        "ANALYZE core.credit_ledger",
    )
    ctx = AccessContext("staff-1", None, None, StaffRole.superadmin, True)
    times = []
    for _ in range(5):
        async with api.kit.database.session(ctx) as session:
            start = time.perf_counter()
            found = await overview.read(session, ctx)
            times.append(time.perf_counter() - start)
    assert found.customers is not None
    assert found.customers.active == 500
    # The best time, because other tests run at the same time.
    assert min(times) < 0.3


# The view as a customer


async def test_a_view_only_reads(paid: Api) -> None:
    await paid.kit.load(GOOD)
    body = paid.body(await paid.ids(), max_credits=100)
    credits = await paid.kit.all("SELECT id FROM core.credit_ledger")
    # Without a start, there is no view.
    assert await status(paid, "GET", "/v1/credits", **viewer()) == 403
    started = await call(paid, "POST", VIEW, WHY, **staff("support"))
    assert started.status_code == 201
    assert await status(paid, "GET", "/v1/plans", **viewer()) == 200
    assert await status(paid, "GET", "/v1/exports", **viewer()) == 200
    # Spending, prices with contact values, files and all changes are closed.
    export = {"entity": "person", "ids": body["ids"], "columns": ["full_name"]}
    for method, path, data in (
        ("POST", "/v1/reveal", body),
        ("POST", "/v1/price", body),
        ("POST", "/v1/exports", export | {"key": "k", "format": "csv", "max_credits": 9}),
        ("POST", "/v1/exports/price", export),
        ("GET", f"/v1/exports/{uuid.uuid4()}/file", None),
        ("POST", "/v1/payments/checkout", {}),
        ("PUT", "/v1/credits/limits/user-1", {"credits": 5}),
        ("POST", "/v1/views", {}),
        ("DELETE", "/v1/suppression/1", None),
        ("GET", "/v1/admin/accounts/a", None),
    ):
        answer = await call(paid, method, path, data, **viewer())
        assert (answer.status_code, answer.json()["error"]["code"]) == (403, "view_only"), path
    assert await paid.kit.all("SELECT id FROM core.credit_ledger") == credits


async def test_a_view_is_for_one_person_one_account_and_30_minutes(api: Api) -> None:
    assert await status(api, "POST", VIEW, WHY, **staff()) == 201
    path = "/v1/plans"
    assert await status(api, "GET", path, **viewer()) == 200
    assert await status(api, "GET", path, **viewer(sub="staff-2")) == 403
    assert await status(api, "GET", path, **viewer(acc="b")) == 403
    # The rest of the time, for the banner.
    found = (await call(api, "GET", VIEW, **staff())).json()
    assert found["account_id"] == "a"
    await run_as(
        api.kit.urls.superuser,
        "UPDATE core.view_sessions SET started_at = started_at - interval '31 minutes',"
        " ends_at = ends_at - interval '31 minutes'",
    )
    answer = await call(api, "GET", path, **viewer())
    assert (answer.status_code, answer.json()["error"]["code"]) == (403, "view_ended")
    assert (await call(api, "GET", VIEW, **staff())).json() is None


async def test_a_view_of_the_credits_writes_nothing(paid: Api) -> None:
    """A new account gets its free credits at its first request, and not from staff."""
    kit = paid.kit
    await call(paid, "POST", "/v1/admin/accounts/new/view", WHY, **staff())
    count = "SELECT count(*) AS n FROM core.credit_ledger"
    before = await kit.all(count)
    answer = await call(paid, "GET", "/v1/credits", **viewer(acc="new"))
    assert (answer.status_code, answer.json()["total"]) == (200, 0)
    assert await kit.all(count) == before


async def test_the_start_and_the_end_of_a_view(api: Api) -> None:
    assert await status(api, "POST", VIEW, {"reason": "no"}, **staff()) == 422
    assert await status(api, "POST", VIEW, WHY, **staff()) == 201
    # A new view ends the one before it.
    assert await status(api, "POST", "/v1/admin/accounts/b/view", WHY, **staff()) == 201
    assert await status(api, "GET", "/v1/plans", **viewer()) == 403
    assert await status(api, "GET", "/v1/plans", **viewer(acc="b")) == 200
    assert await status(api, "DELETE", "/v1/admin/accounts/b/view", **staff()) == 204
    assert await status(api, "GET", "/v1/plans", **viewer(acc="b")) == 403
    rows = await api.kit.all("SELECT action, target, reason FROM core.audit_log ORDER BY id")
    assert [tuple(row.values()) for row in rows] == [
        ("view.start", "account:a", WHY["reason"]),
        ("view.end", "account:a", None),
        ("view.start", "account:b", WHY["reason"]),
        ("view.end", "account:b", None),
    ]


async def test_a_token_cannot_mix_a_view_and_staff_rights(api: Api) -> None:
    await call(api, "POST", VIEW, WHY, **staff())
    for change in ({"staff": "superadmin"}, {"mfa": False}, {"acc": None, "role": None}):
        assert await status(api, "GET", "/v1/plans", **(viewer() | change)) == 401


async def test_no_view_without_the_database(api: Api) -> None:
    await call(api, "POST", VIEW, WHY, **staff())
    database, closed = api.app.state.database, Database("postgresql+asyncpg://u:p@127.0.0.1:1/db")
    api.app.state.database = closed
    try:
        assert await status(api, "GET", "/v1/plans", **viewer()) == 500
    finally:
        api.app.state.database = database
        await closed.dispose()


def test_the_list_of_the_view_has_no_file_and_no_contact_value() -> None:
    one = uuid.uuid4()
    for method, path, good in (
        ("GET", "/v1/fields", True),
        ("GET", f"/v1/exports/{one}/receipt/rows", True),
        ("POST", "/v1/search/person", True),
        ("POST", "/v1/search/company/counts", True),
        ("POST", "/v1/search/person/sentence", False),
        ("GET", f"/v1/exports/{one}/file", False),
        ("GET", "/v1/exports/../admin/jobs", False),
        ("GET", "/v1/credits/", False),
        ("GET", "/v1/credits\n", False),
        ("HEAD", "/v1/exports", False),
    ):
        assert any(m == method and p.fullmatch(path) for m, p in VIEW_READS) is good, path
