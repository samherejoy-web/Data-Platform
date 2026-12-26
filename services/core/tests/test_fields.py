import asyncio
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from conftest import DatabaseUrls, run_as, scalars, signed
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError
from prooflead.fields.models import FieldCreate, FieldDef, FieldType, FieldUpdate
from prooflead.fields.service import FieldService

ADMIN = "/v1/admin/fields"
FIELD: dict[str, Any] = {
    "key": "shoe_size",
    "label": "Shoe size",
    "entity": "person",
    "type": "integer",
    "group_name": "Person",
}
STAFF = AccessContext("staff-1", None, None, StaffRole.superadmin, True)


def staff(**changes: object) -> Any:
    """Client auth for a superadmin. A change makes a different person."""
    values: dict[str, object] = {"acc": None, "role": None, "staff": "superadmin", "mfa": True}
    return signed(**values | changes)


USER: dict[str, object] = {"acc": "a", "role": "member", "staff": None, "mfa": False}


@pytest.fixture
def api(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls
) -> Iterator[TestClient]:
    with TestClient(create_app(make_settings(database_url=database_urls.app))) as client:
        client.auth = staff()
        yield client


def create(api: TestClient, **changes: object) -> dict[str, Any]:
    response = api.post(ADMIN, json=FIELD | changes)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def archive(api: TestClient, field: dict[str, Any]) -> dict[str, Any]:
    response = api.post(
        f"{ADMIN}/{field['id']}/archive",
        json={"version": field["version"], "reason": "Not in use"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def assert_error(response: Any, status: int, code: str, *fields: str) -> None:
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    if fields:
        assert set(error["fields"]) == set(fields)


def audit_actions(database_urls: DatabaseUrls) -> list[object]:
    query = text("SELECT action FROM core.audit_log ORDER BY id")
    return asyncio.run(scalars(database_urls.superuser, query))


async def fill(database_urls: DatabaseUrls, count: int, filterable: bool = False) -> None:
    """Adds rows directly, to come near a limit."""
    statement = (
        "INSERT INTO core.field_defs"
        " (key, label, entity, type, group_name, position, storage, filterable)"
        " SELECT 'filler_' || n, 'Filler', 'person', 'text', 'Person', n, 'attributes', {}"
        " FROM generate_series(1, {}) AS n"
    )
    await run_as(database_urls.superuser, statement.format(bool(filterable), int(count)))


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ADMIN),
        ("POST", ADMIN),
        ("PATCH", f"{ADMIN}/{uuid.uuid4()}"),
        ("POST", f"{ADMIN}/{uuid.uuid4()}/archive"),
        ("POST", f"{ADMIN}/{uuid.uuid4()}/restore"),
        ("PUT", f"{ADMIN}/reorder"),
    ],
)
@pytest.mark.parametrize(
    "who", [USER, {"staff": "support"}, {"mfa": False}], ids=["user", "support", "no-mfa"]
)
def test_admin_routes_need_the_right_staff(
    api: TestClient, method: str, path: str, who: dict[str, object]
) -> None:
    response = api.request(method, path, json={}, auth=staff(**who))

    assert response.status_code == 403, response.text


def test_operations_can_manage_fields(api: TestClient) -> None:
    response = api.post(ADMIN, json=FIELD, auth=staff(staff="operations"))

    assert response.status_code == 201, response.text


def test_the_field_list_needs_a_token(api: TestClient) -> None:
    api.auth = None

    assert api.get("/v1/fields").status_code == 401


def test_create_and_read(api: TestClient) -> None:
    first = create(api, synonyms=["Shoe", "Size"])
    second = create(api, key="hat_size", label="Hat size")

    assert first | FIELD == first
    assert (first["storage"], first["status"], first["version"]) == ("attributes", "active", 1)
    assert (first["synonyms"], second["position"]) == (["Shoe", "Size"], first["position"] + 1)
    response = api.get("/v1/fields", auth=staff(**USER))
    assert response.status_code == 200
    assert response.json() == [first, second]
    assert api.get("/v1/fields?entity=company", auth=staff(**USER)).json() == []


def test_users_see_only_visible_and_active_fields(api: TestClient) -> None:
    shown = create(api)
    hidden = create(api, key="hidden_one", visible=False)
    old = archive(api, create(api, key="old_one"))

    assert api.get("/v1/fields", auth=staff(**USER)).json() == [shown]
    assert api.get("/v1/fields").json() == [shown]
    assert api.get(ADMIN).json() == [shown, hidden]
    assert api.get(f"{ADMIN}?status=archived").json() == [old]


@pytest.mark.parametrize("key", ["a", "1abc", "Abc", "_ab", "ab-c", "ab c", "a" * 49, "abc\n"])
def test_a_bad_key_is_rejected(api: TestClient, key: str) -> None:
    assert_error(api.post(ADMIN, json=FIELD | {"key": key}), 422, "invalid_request", "key")


@pytest.mark.parametrize("key", ["ab", "a" * 48, "a_1"])
def test_a_good_key_is_accepted(api: TestClient, key: str) -> None:
    create(api, key=key)


def test_a_key_cannot_be_used_again(api: TestClient) -> None:
    field = create(api)
    assert_error(api.post(ADMIN, json=FIELD), 422, "key_taken", "key")
    archive(api, field)

    assert_error(api.post(ADMIN, json=FIELD | {"entity": "company"}), 422, "key_taken", "key")


@pytest.mark.parametrize(
    "label", ["Verified email", "Verify date", "EMAIL VERIFICATION", "Ver\u200bified"]
)
@pytest.mark.parametrize("name", ["label", "group_name"])
def test_customer_text_cannot_say_verified(api: TestClient, name: str, label: str) -> None:
    assert_error(api.post(ADMIN, json=FIELD | {name: label}), 422, "invalid_request", name)
    field = create(api)
    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, name: label})
    assert_error(response, 422, "invalid_request", name)


@pytest.mark.parametrize(
    ("name", "value"),
    [("key", "other_key"), ("entity", "company"), ("type", "text"), ("storage", "column")],
)
def test_fixed_values_cannot_change(api: TestClient, name: str, value: str) -> None:
    field = create(api)

    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, name: value})

    assert_error(response, 422, "invalid_request", name)
    assert api.get(ADMIN).json() == [field]


def test_storage_cannot_be_chosen(api: TestClient) -> None:
    response = api.post(ADMIN, json=FIELD | {"storage": "column"})

    assert_error(response, 422, "invalid_request", "storage")


def test_update_changes_only_the_sent_values(api: TestClient) -> None:
    field = create(api, min_plan="starter", synonyms=["Shoe"])

    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, "label": "Foot size"})

    assert response.status_code == 200, response.text
    assert response.json() == field | {"label": "Foot size", "version": 2}
    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 2, "min_plan": None})
    assert response.json() == field | {"label": "Foot size", "version": 3, "min_plan": None}


def test_an_old_version_is_a_conflict(api: TestClient) -> None:
    field = create(api)
    path = f"{ADMIN}/{field['id']}"
    saved = api.patch(path, json={"version": 1, "label": "First save"}).json()

    for response in (
        api.patch(path, json={"version": 1, "label": "Second save"}),
        api.post(f"{path}/archive", json={"version": 1, "reason": "Not in use"}),
    ):
        assert_error(response, 409, "version_conflict")
    assert api.get(ADMIN).json() == [saved]
    archived = archive(api, saved)
    assert_error(api.post(f"{path}/restore", json={"version": 2}), 409, "version_conflict")
    assert api.get(f"{ADMIN}?status=archived").json() == [archived]


def test_an_unknown_field_is_not_found(api: TestClient) -> None:
    response = api.patch(f"{ADMIN}/{uuid.uuid4()}", json={"version": 1})

    assert_error(response, 404, "not_found")


@pytest.mark.parametrize("field_type", ["email", "phone"])
@pytest.mark.parametrize("switch", ["filterable", "sortable"])
def test_contact_fields_cannot_be_filtered_or_sorted(
    api: TestClient, field_type: str, switch: str
) -> None:
    response = api.post(ADMIN, json=FIELD | {"type": field_type, switch: True})
    assert_error(response, 422, "invalid_request", switch)

    field = create(api, type=field_type)
    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, switch: True})
    assert_error(response, 422, "invalid_request", switch)


@pytest.mark.parametrize("field_type", ["email", "phone"])
def test_contact_fields_are_always_personal_data(api: TestClient, field_type: str) -> None:
    field = create(api, type=field_type, personal_data=False)
    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, "personal_data": False})

    assert (field["personal_data"], response.json()["personal_data"]) == (True, True)


def test_the_field_limit(api: TestClient, database_urls: DatabaseUrls) -> None:
    asyncio.run(fill(database_urls, 499))
    last = create(api)
    archive(api, last)  # An archived field still counts.

    assert_error(api.post(ADMIN, json=FIELD | {"key": "one_more"}), 422, "field_limit")


def test_the_filterable_limit(api: TestClient, database_urls: DatabaseUrls) -> None:
    asyncio.run(fill(database_urls, 199, filterable=True))
    archive(api, create(api, filterable=True))
    other = create(api, key="other_one")

    response = api.post(ADMIN, json=FIELD | {"key": "one_more", "filterable": True})
    assert_error(response, 422, "field_limit")
    response = api.patch(f"{ADMIN}/{other['id']}", json={"version": 1, "filterable": True})
    assert_error(response, 422, "field_limit")


def test_a_filterable_field_can_be_saved_at_the_limit(
    api: TestClient, database_urls: DatabaseUrls
) -> None:
    asyncio.run(fill(database_urls, 199, filterable=True))
    field = create(api, filterable=True)

    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1, "filterable": True})

    assert response.status_code == 200, response.text


async def test_two_creates_at_the_limit_make_one_field(database_urls: DatabaseUrls) -> None:
    await fill(database_urls, 499)
    database = Database(database_urls.app, pool_size=2, max_overflow=0)

    async def second() -> None:
        async with database.session(STAFF) as session:
            await FieldService(session, STAFF).create(FieldCreate(**FIELD | {"key": "second"}))

    async with database.session(STAFF) as session:
        await FieldService(session, STAFF).create(FieldCreate(**FIELD))
        task = asyncio.create_task(second())
        # The second create must wait until this transaction ends.
        done, _ = await asyncio.wait({task}, timeout=0.5)
        assert not done
    with pytest.raises(ApiError) as error:
        await task
    await database.dispose()

    assert error.value.code == "field_limit"
    count = await scalars(database_urls.superuser, text("SELECT count(*) FROM core.field_defs"))
    assert count == [500]


def test_archive_needs_a_reason(api: TestClient) -> None:
    field = create(api)

    for reason in ("no", "    a    "):
        response = api.post(f"{ADMIN}/{field['id']}/archive", json={"version": 1, "reason": reason})
        assert_error(response, 422, "invalid_request", "reason")


def test_archive_and_restore(api: TestClient) -> None:
    field = create(api)
    archived = archive(api, field)

    assert (archived["status"], archived["version"]) == ("archived", 2)
    assert archived["archived_at"] is not None
    assert api.get("/v1/fields").json() == []
    again = api.post(f"{ADMIN}/{field['id']}/archive", json={"version": 2, "reason": "Not in use"})
    assert_error(again, 409, "field_archived")

    response = api.post(f"{ADMIN}/{field['id']}/restore", json={"version": 2})

    assert response.json() == field | {"version": 3}
    response = api.post(f"{ADMIN}/{field['id']}/restore", json={"version": 3})
    assert_error(response, 409, "field_active")


_ARCHIVED_AT = "UPDATE core.field_defs SET archived_at = now() - interval "


@pytest.mark.parametrize(
    ("change", "status"),
    [(_ARCHIVED_AT + "'29 days 23 hours'", 200), (_ARCHIVED_AT + "'30 days 1 minute'", 409)],
    ids=["in-time", "late"],
)
def test_restore_works_for_30_days(
    api: TestClient, database_urls: DatabaseUrls, change: str, status: int
) -> None:
    field = archive(api, create(api))
    asyncio.run(run_as(database_urls.superuser, change))

    response = api.post(f"{ADMIN}/{field['id']}/restore", json={"version": 2})

    assert response.status_code == status, response.text
    if status == 409:
        assert_error(response, 409, "restore_expired")


def test_reorder(api: TestClient) -> None:
    ids = [create(api, key=key)["id"] for key in ("one", "two", "three")]
    archive(api, create(api, key="old_one"))
    order = [ids[2], ids[0], ids[1]]

    response = api.put(f"{ADMIN}/reorder", json={"entity": "person", "ids": order})

    assert response.status_code == 200, response.text
    assert [field["id"] for field in response.json()] == order
    assert [field["id"] for field in api.get("/v1/fields").json()] == order
    assert {field["version"] for field in response.json()} == {1}


def test_reorder_needs_each_active_field_once(api: TestClient) -> None:
    one, two = (create(api, key=key)["id"] for key in ("one", "two"))
    old = archive(api, create(api, key="old_one"))["id"]
    company = create(api, key="company_one", entity="company")["id"]

    for ids in (
        [one],
        [two, one, one],
        [one, one],
        [two, one, old],
        [two, one, company],
        [two, str(uuid.uuid4())],
    ):
        response = api.put(f"{ADMIN}/reorder", json={"entity": "person", "ids": ids})
        assert_error(response, 422, "invalid_request", "ids")
    assert [field["id"] for field in api.get("/v1/fields?entity=person").json()] == [one, two]


def test_each_change_makes_one_audit_row(api: TestClient, database_urls: DatabaseUrls) -> None:
    field = create(api)
    path = f"{ADMIN}/{field['id']}"
    api.patch(path, json={"version": 1, "label": "Foot size"})
    api.patch(path, json={"version": 1, "label": "Lost"})  # A failed change makes no row.
    api.post(f"{path}/archive", json={"version": 2, "reason": "Not in use"})
    api.post(f"{path}/restore", json={"version": 3})
    api.put(f"{ADMIN}/reorder", json={"entity": "person", "ids": [field["id"]]})
    api.get(ADMIN)

    assert audit_actions(database_urls) == [
        "field.create",
        "field.update",
        "field.archive",
        "field.restore",
        "field.reorder",
    ]
    row = text(
        "SELECT concat_ws('|', actor_id, target, before->>'status', after->>'status', reason)"
        " FROM core.audit_log WHERE action = 'field.archive'"
    )
    assert asyncio.run(scalars(database_urls.superuser, row)) == [
        "user-1|field:shoe_size|active|archived|Not in use"
    ]


async def test_only_staff_can_write_fields(database_urls: DatabaseUrls) -> None:
    database = Database(database_urls.app)
    user = AccessContext("user-1", "a", None, None, False)
    insert = text(
        "INSERT INTO core.field_defs (key, label, entity, type, group_name, position, storage)"
        " VALUES ('ab', 'A', 'person', 'text', 'Person', 1, 'attributes')"
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        async with database.session(user) as session:
            await session.execute(insert)
    async with database.session(STAFF) as session:
        await session.execute(insert)
    async with database.session(user) as session:
        changed = await session.execute(text("UPDATE core.field_defs SET label = 'x' RETURNING 1"))
        assert changed.all() == []
        assert await session.scalar(text("SELECT label FROM core.field_defs")) == "A"
    with pytest.raises(DBAPIError, match="permission denied"):
        async with database.session(STAFF) as session:
            await session.execute(text("DELETE FROM core.field_defs"))
    await database.dispose()


def coerce(field_type: str, raw: object) -> tuple[object, str | None]:
    result = FieldService.coerce(FieldDef(type=FieldType(field_type)), raw)
    return result.value, result.error


@pytest.mark.parametrize(
    ("field_type", "raw", "value"),
    [
        ("integer", "1,200", 1200),
        ("integer", " -15 ", -15),
        ("integer", "1,200,000", 1200000),
        ("integer", "1,20,000", 120000),
        ("integer", "12,00,000", 1200000),
        ("integer", "-10,00,00,000", -100000000),
        ("decimal", "1,20,000.50", Decimal("120000.50")),
        ("integer", 7, 7),
        ("integer", 7.0, 7),
        ("decimal", "1,200.50", Decimal("1200.50")),
        ("decimal", 0.1, Decimal("0.1")),
        ("date", "2026-12-24", date(2026, 12, 24)),
        ("date", date(2026, 12, 24), date(2026, 12, 24)),
        *(("boolean", raw, True) for raw in ("yes", "TRUE", "1", 1, True)),
        *(("boolean", raw, False) for raw in ("No", "false", "0", 0, False)),
        ("url", " https://acme.example/a?b=1 ", "https://acme.example/a?b=1"),
        ("keyword_list", "a; b,c;;a, b ", ["a", "b", "c"]),
        ("keyword_list", ["a", " a ", "b"], ["a", "b"]),
        ("text", " A\u200bc\x00me\ufeff\nLtd\x07 ", "Acme Ltd"),
        ("keyword", "Sen\u200dior", "Senior"),
        ("email", " ana@acme.example ", "ana@acme.example"),
        ("phone", "+1 (415) 555-0100", "+1 (415) 555-0100"),
        ("integer", "", None),
        ("text", "  \u200b ", None),
        ("date", None, None),
        ("keyword_list", " ; , ", None),
    ],
)
def test_coerce_accepts(field_type: str, raw: object, value: object) -> None:
    assert coerce(field_type, raw) == (value, None)


@pytest.mark.parametrize(
    ("field_type", "raw"),
    [
        ("integer", "1.5"),
        ("integer", 1.5),
        ("integer", "12,00"),
        ("integer", "1,2,3"),
        ("integer", "123,45,000"),
        ("integer", "1,20,00"),
        ("integer", "1,200,00,000"),
        ("integer", "1_000"),
        ("integer", "9223372036854775808"),
        ("integer", "9" * 5000),
        ("integer", True),
        ("integer", float("inf")),
        ("decimal", "NaN"),
        ("decimal", float("nan")),
        ("decimal", "1e5"),
        ("date", "2026-02-30"),
        ("date", "20260730"),
        ("boolean", "maybe"),
        ("boolean", 2),
        ("url", "javascript:alert(1)"),
        ("url", "java\x00script:alert(1)"),
        ("url", "data:text/html,x"),
        ("url", "acme.example"),
        ("url", "https://"),
        ("url", "https://[bad"),
        ("url", "https://acme.example/a b"),
        ("email", "ana@acme"),
        ("email", "a b@acme.example"),
        ("phone", "call me"),
        ("phone", "12"),
        ("text", {"a": 1}),
        ("keyword_list", [{"a": 1}]),
    ],
)
def test_coerce_rejects(field_type: str, raw: object) -> None:
    value, error = coerce(field_type, raw)

    assert value is None
    assert error


@pytest.mark.parametrize(
    "text",
    [
        "\u0c38\u0c3e\u0c2b\u0c4d\u200c\u0c1f\u0c4d",  # Telugu
        "\u0d05\u0d35\u0d7b \u0d28\u0d4d\u200d",  # Malayalam, an old chillu form
        "\u0915\u094d\u200d\u0937",  # Hindi, a half form
        "\u0930\u094d\u200c\u0915",  # Hindi, a visible virama
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u06c1",  # Urdu
        "\u0995\u09cd\u200d",  # Bengali
        "\u0a15\u0a4d\u200d",  # Gurmukhi
        "\u0a95\u0acd\u200d",  # Gujarati
        "\u0b15\u0b4d\u200c",  # Odia
        "\u0b95\u0bcd\u200c",  # Tamil
        "\u0c95\u0ccd\u200d",  # Kannada
    ],
)
@pytest.mark.parametrize("field_type", ["text", "keyword"])
def test_coerce_keeps_joiners_that_carry_spelling(field_type: str, text: str) -> None:
    assert coerce(field_type, text) == (text, None)


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("Sen\u200dior", "Senior"),
        ("Sen\u200cior", "Senior"),
        ("\u200d\u0915", "\u0915"),  # Nothing comes before the joiner.
        ("\u0915 \u200c\u0915", "\u0915 \u0915"),  # A space comes before it.
        ("\u0967\u200d", "\u0967"),  # A digit is not a letter or a mark.
        ("\u0915\u200d\u200d\u200c", "\u0915\u200d"),  # Only one directly after the letter.
        ("\u0915\u200b\u2060\ufeff", "\u0915"),
    ],
)
def test_coerce_removes_other_joiners(raw: str, value: str) -> None:
    assert coerce("text", raw) == (value, None)


@pytest.mark.parametrize(
    "hidden",
    [
        "\u00ad",
        "\u200b",
        "\u200c",
        "\u200d",
        "\u2062",
        "\u202e",
        "\u034f",
        "\ufe0f",
        "\u115f",
        "\u17b4",
        "\u180b",
        "\u3164",
        "\uffa0",
        "\U000e0101",
    ],
)
@pytest.mark.parametrize(
    "name",
    [
        "label",
        "group_name",
    ],
)
def test_customer_text_has_no_invisible_characters(api: TestClient, name: str, hidden: str) -> None:
    body = {name: f"Veri{hidden}fied email"}
    assert_error(api.post(ADMIN, json=FIELD | body), 422, "invalid_request", name)
    assert_error(api.post(ADMIN, json=FIELD | {name: f"Shoe{hidden}"}), 422, "invalid_request")
    field = create(api)
    response = api.patch(f"{ADMIN}/{field['id']}", json={"version": 1} | body)
    assert_error(response, 422, "invalid_request", name)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"label": None},
        {"label": " Shoe size ", "synonyms": ["Shoe"], "visible": True, "min_plan": None},
        {"personal_data": False},
    ],
    ids=["empty", "null", "same", "same-switch"],
)
def test_an_update_that_changes_nothing_writes_nothing(
    api: TestClient, database_urls: DatabaseUrls, changes: dict[str, object]
) -> None:
    field = create(api, synonyms=["Shoe"])
    path = f"{ADMIN}/{field['id']}"

    response = api.patch(path, json={"version": 1} | changes)

    assert response.status_code == 200, response.text
    assert response.json() == field
    assert api.get(ADMIN).json() == [field]
    assert audit_actions(database_urls) == ["field.create"]
    assert_error(api.patch(path, json={"version": 2} | changes), 409, "version_conflict")


async def test_two_saves_of_one_field_keep_the_first(database_urls: DatabaseUrls) -> None:
    database = Database(database_urls.app, pool_size=2, max_overflow=0)
    async with database.session(STAFF) as session:
        field_id = (await FieldService(session, STAFF).create(FieldCreate(**FIELD))).id

    async def second() -> None:
        async with database.session(STAFF) as session:
            await FieldService(session, STAFF).update(field_id, FieldUpdate(label="Second"), 1)

    async with database.session(STAFF) as session:
        await FieldService(session, STAFF).update(field_id, FieldUpdate(label="First"), 1)
        task = asyncio.create_task(second())
        # The second save must wait until this transaction ends.
        done, _ = await asyncio.wait({task}, timeout=0.5)
        assert not done
    with pytest.raises(ApiError) as error:
        await task
    await database.dispose()

    assert error.value.code == "version_conflict"
    saved = text("SELECT concat_ws('|', label, version) FROM core.field_defs")
    assert await scalars(database_urls.superuser, saved) == ["First|2"]


def test_coerce_does_not_fail_on_a_huge_number() -> None:
    value, error = coerce("integer", 10**5000)

    assert value is None
    assert error


def test_coerce_says_that_a_date_is_ambiguous() -> None:
    assert coerce("date", "12/05/2026") == (
        None,
        "This date is ambiguous. Write it as YYYY-MM-DD.",
    )


def test_coerce_does_not_repeat_the_value_in_the_error() -> None:
    _, error = coerce("email", "secret-value")

    assert error
    assert "secret" not in error


def test_update_type_has_no_fixed_values() -> None:
    assert not {"key", "entity", "type", "storage"} & set(FieldUpdate.model_fields)


@pytest.mark.parametrize(
    "label",
    [
        "\u0939\u093f\u0928\u094d\u0926\u0940",  # Hindi
        "\u09ac\u09be\u0982\u09b2\u09be",  # Bengali
        "\u0ba4\u0bae\u0bbf\u0bb4\u0bcd",  # Tamil
        "\u0c24\u0c46\u0c32\u0c41\u0c17\u0c41",  # Telugu
        "Caf\u0065\u0301",  # A Latin accent as its own character
    ],
)
def test_a_label_keeps_its_marks(api: TestClient, label: str) -> None:
    assert create(api, label=label)["label"] == label


def test_the_plan_of_a_field_must_exist(api: TestClient) -> None:
    body = FIELD | {"key": "with_plan", "min_plan": "starer"}
    response = api.post(ADMIN, json=body)
    assert response.status_code == 422, response.text
    assert set(response.json()["error"]["fields"]) == {"min_plan"}
    field = create(api, min_plan="starter")
    path = f"{ADMIN}/{field['id']}"
    assert api.patch(path, json={"version": 1, "min_plan": "starer"}).status_code == 422
    assert api.patch(path, json={"version": 1, "min_plan": "growth"}).status_code == 200
