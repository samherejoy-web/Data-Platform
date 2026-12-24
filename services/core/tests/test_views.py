import asyncio
import json
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import DatabaseUrls
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from prooflead.app import create_app
from prooflead.auth import current
from prooflead.config import Settings
from prooflead.db import AccessContext, Role

VIEW = {"name": "US founders", "filters": {"country": ["US"]}, "columns": ["full_name"]}


@pytest.fixture
def app(make_settings: Callable[..., Settings], database_urls: DatabaseUrls) -> FastAPI:
    return create_app(make_settings(database_url=database_urls.app))


@pytest.fixture
def sign_in(app: FastAPI) -> Callable[..., None]:
    def sign_in(account_id: str | None = "a", user_id: str = "user-1") -> None:
        context = AccessContext(user_id, account_id, Role.member, None, False)
        app.dependency_overrides[current] = lambda: context

    sign_in()
    return sign_in


@pytest.fixture
def api(client: TestClient, sign_in: Callable[..., None]) -> TestClient:
    return client


def create(api: TestClient, **changes: object) -> dict[str, object]:
    response = api.post("/v1/views", json=VIEW | changes)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/views"),
        ("POST", "/v1/views"),
        ("PATCH", f"/v1/views/{uuid.uuid4()}"),
        ("DELETE", f"/v1/views/{uuid.uuid4()}"),
    ],
)
def test_views_need_a_sign_in(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path, json=VIEW | {"version": 1})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_views_need_an_account(api: TestClient, sign_in: Callable[..., None]) -> None:
    sign_in(account_id=None)

    response = api.post("/v1/views", json=VIEW)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_create_and_list(api: TestClient) -> None:
    created = create(api)
    create(api, name="A first view")

    assert created | VIEW == created
    assert (created["owner_id"], created["version"]) == ("user-1", 1)
    assert created["created_at"] == created["updated_at"]
    assert [view["name"] for view in api.get("/v1/views").json()] == ["A first view", "US founders"]


def test_an_account_cannot_reach_views_of_another(
    api: TestClient, sign_in: Callable[..., None]
) -> None:
    view = create(api)
    sign_in(account_id="b")

    assert api.get("/v1/views").json() == []
    assert api.patch(f"/v1/views/{view['id']}", json={"version": 1, "name": "x"}).status_code == 404
    assert api.delete(f"/v1/views/{view['id']}").status_code == 404
    sign_in(account_id="a")
    assert api.get("/v1/views").json() == [view]


def test_update_changes_only_the_sent_values(api: TestClient) -> None:
    view = create(api)

    response = api.patch(f"/v1/views/{view['id']}", json={"version": 1, "name": "Renamed"})

    assert response.status_code == 200
    changed = response.json()
    assert (changed["name"], changed["version"]) == ("Renamed", 2)
    assert (changed["filters"], changed["columns"]) == (VIEW["filters"], VIEW["columns"])
    assert changed["updated_at"] > view["updated_at"]


def test_an_old_version_is_a_conflict(api: TestClient) -> None:
    view = create(api)
    api.patch(f"/v1/views/{view['id']}", json={"version": 1, "name": "First save"})

    response = api.patch(f"/v1/views/{view['id']}", json={"version": 1, "name": "Second save"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "version_conflict"
    assert [item["name"] for item in api.get("/v1/views").json()] == ["First save"]


def test_update_needs_a_version(api: TestClient) -> None:
    view = create(api)

    response = api.patch(f"/v1/views/{view['id']}", json={"name": "Renamed"})

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"version"}


@pytest.mark.parametrize("version", [-1, 0, 2**31])
def test_a_version_outside_the_column_range_is_rejected(api: TestClient, version: int) -> None:
    view = create(api)

    response = api.patch(f"/v1/views/{view['id']}", json={"version": version, "name": "x"})

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"version"}


def test_the_largest_version_is_accepted(api: TestClient) -> None:
    view = create(api)

    response = api.patch(f"/v1/views/{view['id']}", json={"version": 2**31 - 1, "name": "x"})

    assert response.status_code == 409


def test_delete(api: TestClient) -> None:
    view = create(api)

    assert api.delete(f"/v1/views/{view['id']}").status_code == 204
    assert api.get("/v1/views").json() == []
    assert api.delete(f"/v1/views/{view['id']}").json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", ""),
        ("name", "   "),
        ("name", "x" * 81),
        ("name", "a\x00b"),
        ("filters", {"q": "a\x00b"}),
        ("filters", {"q": "\ud800"}),
        ("filters", []),
        ("columns", ["a\x00b"]),
        ("columns", "full_name"),
    ],
)
def test_bad_values_are_rejected(api: TestClient, field: str, value: object) -> None:
    # httpx cannot encode a lone surrogate, so the body is plain ASCII JSON.
    response = api.post(
        "/v1/views",
        content=json.dumps(VIEW | {field: value}),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_number_that_is_not_json_is_rejected(api: TestClient) -> None:
    response = api.post(
        "/v1/views",
        content='{"name": "n", "filters": {"a": NaN}, "columns": []}',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422


def test_a_backslash_is_not_a_zero_character(api: TestClient) -> None:
    filters = {"q": "\\u0000"}

    assert create(api, filters=filters)["filters"] == filters


def test_a_name_of_80_characters_is_accepted(api: TestClient) -> None:
    assert create(api, name="x" * 80)["name"] == "x" * 80


def test_an_account_can_have_200_views(api: TestClient, sign_in: Callable[..., None]) -> None:
    for number in range(200):
        create(api, name=f"view {number}")

    response = api.post("/v1/views", json=VIEW)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "view_limit"
    sign_in(account_id="b")
    create(api)


async def all_wait_for_a_lock(connection: AsyncConnection, requests: int) -> None:
    waiting = text(
        "SELECT count(*) FROM pg_locks WHERE NOT granted"
        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    async with asyncio.timeout(5):
        while await connection.scalar(waiting) < requests:  # noqa: ASYNC110 - no event exists
            await asyncio.sleep(0.01)


def test_concurrent_creates_do_not_pass_the_limit(
    api: TestClient, database_urls: DatabaseUrls
) -> None:
    for number in range(199):
        create(api, name=f"view {number}")
    engine = create_async_engine(database_urls.superuser)

    with asyncio.Runner() as runner, ThreadPoolExecutor(max_workers=5) as pool:
        blocker = runner.run(engine.connect().start())
        # Reads continue and inserts wait, so every request is in progress at one time.
        runner.run(blocker.execute(text("LOCK TABLE core.saved_views IN EXCLUSIVE MODE")))
        requests = [pool.submit(api.post, "/v1/views", json=VIEW) for _ in range(5)]
        try:
            runner.run(all_wait_for_a_lock(blocker, 5))
        finally:
            runner.run(blocker.close())  # The rollback releases the lock.
            runner.run(engine.dispose())

    assert sorted(request.result().status_code for request in requests) == [201] + [422] * 4
    assert len(api.get("/v1/views").json()) == 200
