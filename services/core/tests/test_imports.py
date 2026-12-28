import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from conftest import DatabaseUrls, run_as, scalars, signed
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.db import Database
from prooflead.fields.seed import seed
from prooflead.imports.models import PART_BYTES
from prooflead.imports.service import profile_upload
from prooflead.jobs import Job, Queue

HEADER = "First Name,Last Name,Company,Email,Phone"
ROW = "Asha,Rao,Acme,asha.rao@acme.example,555-0100"
FILE = f"{HEADER}\n{ROW}\n".encode()
KEYS = {"data_keys": f"1:{'ab' * 32}", "hash_key": "cd" * 32}
OPERATIONS = {"sub": "staff-1", "acc": None, "role": None, "staff": "operations", "mfa": True}


@pytest.fixture
def settings(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls, bucket: dict[str, str]
) -> Settings:
    asyncio.run(
        run_as(
            database_urls.superuser,
            "TRUNCATE core.import_batches, core.import_parts, core.import_templates,"
            " core.import_rejects, core.jobs",
        )
    )
    asyncio.run(seed(database_urls.owner))
    return make_settings(database_url=database_urls.app, **bucket, **KEYS)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def api(client: TestClient) -> TestClient:
    client.auth = signed(**OPERATIONS)
    return client


def good(response: httpx2.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def error(response: httpx2.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def create(api: TestClient, data: bytes = FILE, **changes: object) -> str:
    body = {"filename": "people.csv", "size_bytes": len(data), "source_name": "Test"} | changes
    return str(good(api.post("/v1/admin/imports", json=body), 201)["id"])


def send(api: TestClient, batch: str, number: int, data: bytes) -> httpx2.Response:
    return api.put(f"/v1/admin/imports/{batch}/parts/{number}", content=data)


def work(app: FastAPI, settings: Settings) -> None:
    """Runs the profile jobs. test_load.py tests the other jobs."""

    async def run() -> None:
        database = Database(settings.database_url)
        cipher = settings.cipher()
        assert cipher

        async def handler(job: Job) -> None:
            await profile_upload(
                database, app.state.storage, cipher, uuid.UUID(job.payload["batch"])
            )

        queue = Queue(database, {"import.profile": handler}, max_attempts=1)
        while await queue.run_one():
            pass
        await database.dispose()

    asyncio.run(run())


@pytest.fixture
def profiled(app: FastAPI, settings: Settings, api: TestClient) -> Callable[..., dict[str, Any]]:
    def make(data: bytes = FILE, **changes: object) -> dict[str, Any]:
        batch = create(api, data, **changes)
        for number, start in enumerate(range(0, len(data), PART_BYTES), start=1):
            good(send(api, batch, number, data[start : start + PART_BYTES]), 204)
        good(api.post(f"/v1/admin/imports/{batch}/complete"))
        work(app, settings)
        return read(api, batch)

    return make


def read(api: TestClient, batch: str) -> dict[str, Any]:
    body: dict[str, Any] = good(api.get(f"/v1/admin/imports/{batch}"))
    return body


def corrected(detail: dict[str, Any], **keys: str) -> list[dict[str, Any]]:
    """The mapping of the page after the operator selected a field for each open column."""
    headers = {column["position"]: column["header"] for column in detail["columns"]}
    items: list[dict[str, Any]] = detail["mapping"]
    for item in items:
        if key := keys.get(headers[item["position"]]):
            item.update(action="map", key=key)
    return items


def save(api: TestClient, detail: dict[str, Any], items: object) -> httpx2.Response:
    body = {"version": detail["version"], "mapping": items}
    return api.put(f"/v1/admin/imports/{detail['id']}/mapping", json=body)


def step(api: TestClient, detail: dict[str, Any], name: str, **more: object) -> httpx2.Response:
    body = {"version": detail["version"]} | more
    return api.post(f"/v1/admin/imports/{detail['id']}/{name}", json=body)


def finish_dry_run(urls: DatabaseUrls) -> None:
    asyncio.run(
        run_as(
            urls.superuser,
            "UPDATE core.import_batches SET status = 'ready' WHERE status = 'dry_run'",
            "UPDATE core.jobs SET status = 'done', lease_until = NULL",
        )
    )


@pytest.mark.parametrize("role", ["support", "finance", "compliance"])
def test_only_two_staff_roles_can_import(client: TestClient, role: str) -> None:
    client.auth = signed(**OPERATIONS | {"staff": role})
    batch = uuid.uuid4()

    assert error(client.get("/v1/admin/imports")) == (403, "forbidden")
    assert error(send(client, str(batch), 1, b"x")) == (403, "forbidden")


def test_an_upload_makes_a_mapping_with_examples(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    detail = profiled()

    assert detail["status"] == "mapping"
    keys = {column["header"]: column["suggested"] for column in detail["columns"]}
    assert keys["First Name"] == "first_name"
    assert keys["Email"] == "primary_email"
    assert keys["Phone"] is None  # An unclear header needs a question.
    assert "mobile_phone" in detail["columns"][4]["choices"]
    assert detail["columns"][3]["examples"] == ["asha.rao@acme.example"]
    assert detail["mapping"][4]["action"] == "undecided"
    assert detail["problems"]
    assert api.get(f"/v1/admin/imports/{detail['id']}").headers["cache-control"] == "no-store"


def test_the_database_has_no_readable_example(
    profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    profiled()

    for table in ("import_batches", "jobs", "audit_log"):
        query = text(f"SELECT t::text FROM core.{table} t")  # noqa: S608 - a fixed name
        content = str(asyncio.run(scalars(database_urls.superuser, query))).lower()
        assert "acme" not in content
        assert "asha" not in content
        # The text of a bytea column is hexadecimal.
        assert b"asha".hex() not in content


def test_a_file_in_parts_arrives_complete(profiled: Callable[..., dict[str, Any]]) -> None:
    data = f"{HEADER}\n".encode() + f"{ROW}\n".encode() * (2 * PART_BYTES // len(ROW))

    assert profiled(data)["status"] == "mapping"


def test_a_repeated_part_replaces_the_same_part(api: TestClient) -> None:
    batch = create(api)

    good(send(api, batch, 1, b"x" * len(FILE)), 204)
    good(send(api, batch, 1, FILE), 204)

    assert good(api.post(f"/v1/admin/imports/{batch}/complete"))["status"] == "profiling"


def test_a_missing_part_stops_the_upload(api: TestClient) -> None:
    batch = create(api)

    response = api.post(f"/v1/admin/imports/{batch}/complete")

    assert error(response) == (409, "parts_missing")
    assert read(api, batch)["status"] == "uploading"


@pytest.mark.parametrize(
    ("number", "data", "expected"),
    [
        (2, FILE, (422, "bad_part")),
        (1, FILE[:-1], (422, "bad_part")),
        (1, b"", (422, "bad_part")),
        (1, b"x" * (PART_BYTES + 1), (413, "too_large")),
    ],
    ids=["number", "short", "empty", "large"],
)
def test_a_bad_part_is_refused(
    api: TestClient, number: int, data: bytes, expected: tuple[int, str]
) -> None:
    assert error(send(api, create(api), number, data)) == expected


def test_no_part_arrives_after_the_upload(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    assert error(send(api, profiled()["id"], 1, FILE)) == (409, "wrong_status")


def test_a_file_that_is_not_readable_fails_with_a_code(
    profiled: Callable[..., dict[str, Any]],
) -> None:
    detail = profiled(b"\x00\x01\x02\x03" * 20, filename="people.xlsx")

    assert (detail["status"], detail["error_code"]) == ("failed", "unreadable")


def test_the_server_refuses_open_problems(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    detail = profiled()

    # The page can fail to show a problem, so the server does the same check.
    for name in ("dry-run", "start"):
        response = step(api, detail, name)
        assert error(response) == (422, "mapping_problems")
        assert response.json()["error"]["fields"] == detail["problems"]


def test_two_columns_cannot_go_to_one_field(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    detail = profiled()
    items = corrected(detail, Phone="mobile_phone", **{"Last Name": "first_name"})

    changed = good(save(api, detail, items))

    assert changed["problems"]
    assert error(step(api, changed, "dry-run")) == (422, "mapping_problems")


def test_a_start_needs_a_dry_run_of_the_same_mapping(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    items = corrected(detail, Phone="mobile_phone")
    detail = good(save(api, detail, items))
    assert detail["problems"] == {}
    assert error(step(api, detail, "start")) == (409, "dry_run_needed")

    good(step(api, detail, "dry-run"))
    finish_dry_run(database_urls)
    detail = read(api, detail["id"])
    assert detail["dry_run_current"]

    detail = good(save(api, detail, corrected(detail, Phone="work_phone")))
    assert not detail["dry_run_current"]
    assert error(step(api, detail, "start")) == (409, "dry_run_needed")

    good(step(api, detail, "dry-run"))
    finish_dry_run(database_urls)
    assert good(step(api, read(api, detail["id"]), "start"))["status"] == "running"


def test_the_next_file_with_the_same_headers_gets_the_mapping(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    detail = good(save(api, detail, corrected(detail, Phone="work_phone")))
    good(step(api, detail, "dry-run"))
    finish_dry_run(database_urls)
    good(step(api, read(api, detail["id"]), "start"))

    second = profiled(f"{HEADER.upper()}\n{ROW}\n".encode())

    assert second["mapping"][4]["key"] == "work_phone"
    assert second["problems"] == {}
    # The operator still does a dry run.
    assert error(step(api, second, "start")) == (409, "dry_run_needed")


def test_an_archived_field_opens_the_problem_again(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    detail = good(save(api, detail, corrected(detail, Phone="mobile_phone")))
    good(step(api, detail, "dry-run"))
    finish_dry_run(database_urls)
    asyncio.run(
        run_as(
            database_urls.superuser,
            "UPDATE core.field_defs SET status = 'archived', archived_at = now()"
            " WHERE key = 'mobile_phone'",
        )
    )

    assert error(step(api, read(api, detail["id"]), "start")) == (422, "mapping_problems")


def test_an_old_version_is_a_conflict(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    detail = profiled()
    good(save(api, detail, detail["mapping"]))

    assert error(save(api, detail, [])) == (409, "version_conflict")
    assert error(step(api, detail, "dry-run")) == (409, "version_conflict")


def test_an_undo_needs_a_reason_and_a_batch_that_ended(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    assert error(step(api, detail, "undo", reason="wrong file")) == (409, "wrong_status")

    done = "UPDATE core.import_batches SET status = 'done'"
    asyncio.run(run_as(database_urls.superuser, done))

    assert error(step(api, detail, "undo")) == (422, "invalid_request")
    assert good(step(api, detail, "undo", reason="wrong file"))["status"] == "undoing"


def test_each_step_makes_one_audit_row(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    detail = good(save(api, detail, corrected(detail, Phone="mobile_phone")))
    good(step(api, detail, "dry-run"))

    query = text("SELECT action FROM core.audit_log ORDER BY id")
    actions = asyncio.run(scalars(database_urls.superuser, query))
    assert actions == ["import.create", "import.profile", "import.mapping", "import.dry_run"]


def test_a_path_in_a_file_name_goes_away(api: TestClient) -> None:
    batch = create(api, filename="C:\\Users\\asha\\people.csv")

    assert read(api, batch)["filename"] == "people.csv"


def test_an_import_does_not_exist(api: TestClient) -> None:
    assert error(api.get(f"/v1/admin/imports/{uuid.uuid4()}")) == (404, "not_found")


def test_no_import_starts_without_the_keys(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls
) -> None:
    with TestClient(create_app(make_settings(database_url=database_urls.app))) as client:
        client.auth = signed(**OPERATIONS)
        body = {"filename": "a.csv", "size_bytes": 5, "source_name": "Test"}
        assert error(client.post("/v1/admin/imports", json=body)) == (503, "keys_missing")


def test_the_list_shows_no_examples(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    profiled()

    batches = good(api.get("/v1/admin/imports"))

    assert [batch["status"] for batch in batches] == ["mapping"]
    assert "asha" not in json.dumps(batches)


def test_the_detail_lists_the_fields_that_a_file_can_fill(
    api: TestClient, profiled: Callable[..., dict[str, Any]]
) -> None:
    assert read(api, create(api))["fields"] == []

    fields = {field["key"]: field for field in profiled()["fields"]}

    assert fields["first_name"] == {
        "key": "first_name",
        "label": "First name",
        "entity": "person",
        "type": "keyword",
    }
    # The system writes this field.
    assert "source_name" not in fields


def test_a_file_without_a_header_stores_no_contact_value(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled(f"{ROW}\n{ROW}\n".encode())

    assert (detail["status"], detail["error_code"]) == ("failed", "no_header")
    query = text("SELECT t::text FROM core.import_batches t")
    assert "asha.rao" not in str(asyncio.run(scalars(database_urls.superuser, query)))


def test_an_import_that_stopped_can_continue(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    good(save(api, detail, corrected(detail, Company="company_name", Phone="mobile_phone")))
    good(step(api, read(api, detail["id"]), "dry-run"))
    finish_dry_run(database_urls)
    good(step(api, read(api, detail["id"]), "start"))

    def stop(code: str) -> None:
        asyncio.run(
            run_as(
                database_urls.superuser,
                f"UPDATE core.import_batches SET error_code = '{code}'",  # noqa: S608
                "UPDATE core.import_batches SET status = 'failed', checkpoint = 1",
                "UPDATE core.jobs SET status = 'failed', lease_until = NULL",
            )
        )

    stop("internal_error")
    assert good(step(api, read(api, detail["id"]), "start"))["status"] == "running"

    # After a part of an undo, some rows are gone. So the import cannot continue.
    stop("undo_failed")
    assert error(step(api, read(api, detail["id"]), "start")) == (409, "wrong_status")
    assert good(step(api, read(api, detail["id"]), "undo", reason="Wrong file"))["status"]


def test_the_audit_log_has_no_values_of_a_lookup(
    api: TestClient, profiled: Callable[..., dict[str, Any]], database_urls: DatabaseUrls
) -> None:
    detail = profiled()
    items = corrected(detail, Company="company_name")
    items[2].update(transform="lookup", argument={"Old Secret": "New"})

    good(save(api, detail, items))

    rows = asyncio.run(
        scalars(database_urls.superuser, text("SELECT t::text FROM core.audit_log t"))
    )
    assert "Secret" not in str(rows)
    assert read(api, detail["id"])["mapping"][2]["argument"] == {"Old Secret": "New"}
