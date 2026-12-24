import asyncio
import hashlib
import io
import json
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx2
import pytest
from conftest import DatabaseUrls, claims, scalars, sign, signed
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from prooflead.app import create_app
from prooflead.audit import verify_chain
from prooflead.brand.models import Brand
from prooflead.config import Settings
from prooflead.db import AccessContext, Database, Role, StaffRole

PUBLIC = "/v1/brand/public"
ADMIN = "/v1/admin/brand"
FIRST = {
    "product_name": "ProofLead",
    "logo_dark_key": None,
    "logo_light_key": None,
    "favicon_key": None,
    "accent": "#ff8d6b",
    "accent_ink": "#331005",
    "support_email": None,
    "sender_name": None,
    "sender_email": None,
    "terms_url": None,
    "privacy_url": None,
    "custom_domain": None,
}
# Visitors do not need these values.
STAFF_ONLY = {"sender_name", "sender_email", "custom_domain"}
FULL = FIRST | {
    "product_name": "Acme Leads",
    "accent": "#ffffff",
    "accent_ink": "#000000",
    "support_email": "help@acme.example",
    "sender_name": "Acme",
    "sender_email": "no-reply@mail.acme.example",
    "terms_url": "https://acme.example/terms?v=1",
    "privacy_url": "https://acme.example/privacy",
    "custom_domain": "app.acme.example",
}
SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
    b"<script>alert(1)</script><path d='M0 0h1'/></svg>"
)
# The claims of a superadmin, and the same person as the database sees them.
STAFF = {"sub": "staff-1", "acc": None, "role": None, "staff": "superadmin", "mfa": True}
SUPERADMIN = AccessContext("staff-1", None, None, StaffRole.superadmin, True)


def png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def app(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls, bucket: dict[str, str]
) -> FastAPI:
    return create_app(make_settings(database_url=database_urls.app, **bucket))


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    """A signed-in superadmin."""
    with TestClient(app) as client:
        client.auth = signed(**STAFF)
        yield client


class Visitor:
    """Sends requests without a token through the client of `api`."""

    def __init__(self, client: TestClient) -> None:
        self._client = client

    def request(self, method: str, path: str, **options: Any) -> httpx2.Response:
        return self._client.request(method, path, auth=lambda request: request, **options)

    def get(self, path: str) -> httpx2.Response:
        return self.request("GET", path)


@pytest.fixture
def visitor(api: TestClient) -> Visitor:
    return Visitor(api)


def save(api: TestClient, version: int | None = None, **changes: object) -> dict[str, Any]:
    response = api.put(f"{ADMIN}/draft", json=FULL | {"version": version} | changes)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def publish(api: TestClient, version: int) -> dict[str, Any]:
    response = api.post(f"{ADMIN}/publish", json={"version": version})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def upload(api: TestClient, data: bytes) -> str:
    response = api.post(f"{ADMIN}/assets", content=data)
    assert response.status_code == 201, response.text
    key: str = response.json()["key"]
    return key


def public_part(values: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in values.items() if name not in STAFF_ONLY}


def error_code(response: httpx2.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def audit_rows(urls: DatabaseUrls) -> list[dict[str, Any]]:
    query = text("SELECT to_jsonb(a) FROM core.audit_log a ORDER BY id")
    return asyncio.run(scalars(urls.superuser, query))  # type: ignore[return-value]


# The public brand


def test_the_first_public_brand_is_prooflead(visitor: Visitor) -> None:
    response = visitor.get(PUBLIC)

    assert response.status_code == 200
    assert response.json() == public_part(FIRST)


def test_the_public_brand_does_not_show_a_draft(api: TestClient, visitor: Visitor) -> None:
    save(api)

    assert visitor.get(PUBLIC).json() == public_part(FIRST)


# Access


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ADMIN),
        ("PUT", f"{ADMIN}/draft"),
        ("POST", f"{ADMIN}/assets"),
        ("GET", f"{ADMIN}/assets/{'0' * 64}.png"),
        ("POST", f"{ADMIN}/publish"),
        ("POST", f"{ADMIN}/{uuid.uuid4()}/restore"),
    ],
)
def test_the_admin_routes_need_a_superadmin(
    api: TestClient, visitor: Visitor, method: str, path: str
) -> None:
    body = FULL | {"version": 1}
    assert error_code(visitor.request(method, path, json=body)) == (401, "unauthorized")
    for changes, code in (
        ({"staff": None, "acc": "a", "role": "owner"}, "forbidden"),
        ({"staff": "support"}, "forbidden"),
        ({"mfa": False}, "mfa_required"),
    ):
        response = api.request(method, path, json=body, auth=signed(**STAFF | changes))
        assert error_code(response) == (403, code)


@pytest.mark.parametrize(
    "ctx",
    [
        AccessContext("", None, None, None, False),
        AccessContext("user-1", "a", Role.owner, None, True),
        AccessContext("staff-1", None, None, StaffRole.superadmin, False),
    ],
    ids=["visitor", "customer", "staff-without-mfa"],
)
async def test_the_database_lets_only_staff_write_and_see_drafts(
    database_urls: DatabaseUrls, ctx: AccessContext
) -> None:
    database = Database(database_urls.app, pool_size=1, max_overflow=0)
    try:
        async with database.session(SUPERADMIN) as session:
            session.add(Brand(status="draft", version=2, **FULL))
            session.add(Brand(status="archived", version=3, **FULL))
        async with database.session(ctx) as session:
            assert list(await session.scalars(select(Brand.status))) == ["published"]
            changed = await session.scalars(
                update(Brand).values(product_name="Evil").returning(Brand.id)
            )
            assert list(changed) == []
        with pytest.raises(DBAPIError, match="row-level security"):
            async with database.session(ctx) as session:
                session.add(Brand(status="archived", version=99, **FULL))
    finally:
        await database.dispose()


@pytest.mark.parametrize("status", ["draft", "published"])
async def test_the_database_keeps_one_draft_and_one_published_brand(
    database_urls: DatabaseUrls, status: str
) -> None:
    database = Database(database_urls.app)
    try:
        with pytest.raises(DBAPIError, match="brand_versions_one_"):
            async with database.session(SUPERADMIN) as session:
                session.add_all(Brand(status=status, version=n, **FULL) for n in (50, 51))
    finally:
        await database.dispose()


# The draft


def test_a_draft_keeps_all_values(api: TestClient) -> None:
    draft = save(api)

    assert draft | FULL == draft
    assert (draft["status"], draft["version"], draft["published_at"]) == ("draft", 2, None)
    overview = api.get(ADMIN).json()
    assert overview["draft"] == draft
    assert overview["published"] | FIRST == overview["published"]
    assert overview["archived"] == []


def test_a_second_save_changes_the_same_draft(api: TestClient) -> None:
    first = save(api)

    second = save(api, first["version"], product_name="New name", support_email=None)

    assert second["id"] == first["id"]
    assert second["version"] > first["version"]
    assert (second["product_name"], second["support_email"]) == ("New name", None)


def test_an_old_draft_version_is_a_conflict(api: TestClient) -> None:
    first = save(api)
    second = save(api, first["version"], product_name="Second")

    for version in (None, first["version"], second["version"] + 1):
        response = api.put(
            f"{ADMIN}/draft", json=FULL | {"version": version, "product_name": "Lost"}
        )
        assert error_code(response) == (409, "version_conflict")

    assert api.get(ADMIN).json()["draft"] == second


def test_a_version_without_a_draft_is_a_conflict(api: TestClient) -> None:
    response = api.put(f"{ADMIN}/draft", json=FULL | {"version": 1})

    assert error_code(response) == (409, "version_conflict")
    assert api.get(ADMIN).json()["draft"] is None


def test_a_page_with_a_published_draft_cannot_change_the_next_draft(api: TestClient) -> None:
    old = save(api)
    publish(api, old["version"])
    new = save(api, product_name="Next")

    response = api.put(f"{ADMIN}/draft", json=FULL | {"version": old["version"]})

    assert error_code(response) == (409, "version_conflict")
    assert api.get(ADMIN).json()["draft"] == new


@pytest.mark.parametrize("with_draft", [False, True])
def test_only_one_of_many_saves_at_one_time_wins(
    api: TestClient, database_urls: DatabaseUrls, with_draft: bool
) -> None:
    version = save(api)["version"] if with_draft else None

    def attempt(number: int) -> httpx2.Response:
        body = FULL | {"version": version, "product_name": f"Name {number}"}
        return api.put(f"{ADMIN}/draft", json=body)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(attempt, range(5)))

    assert sorted(item.status_code for item in responses) == [200] + [409] * 4
    winner = next(item.json() for item in responses if item.status_code == 200)
    assert api.get(ADMIN).json()["draft"] == winner
    assert len(audit_rows(database_urls)) == (2 if with_draft else 1)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("product_name", None),
        ("product_name", ""),
        ("product_name", "  "),
        ("product_name", "x" * 81),
        ("product_name", "a\x00b"),
        ("product_name", "\ud800"),
        ("sender_name", "Acme\nBcc: a@b.example"),
        ("sender_name", "Acme\r"),
        ("sender_name", "Acme\u2028x"),
        ("accent", "red"),
        ("accent", "#fff"),
        ("accent", "#ffffff\n"),
        ("accent_ink", "#00000g"),
        ("support_email", "acme.example"),
        ("support_email", "a@b"),
        ("support_email", "a@acme.example\nBcc: b@acme.example"),
        ("sender_email", "Acme <a@acme.example>"),
        ("terms_url", "http://acme.example/terms"),
        ("terms_url", "javascript:alert(1)"),
        ("terms_url", "https://"),
        ("terms_url", "https://user:pass@acme.example/"),
        ("terms_url", "https://acme.example\\@evil.example/"),
        ("terms_url", "https://acme.example:x/"),
        ("terms_url", "https://acme.example/\n"),
        ("terms_url", 'https://acme.example/"onclick="x'),
        ("privacy_url", "//acme.example/privacy"),
        ("privacy_url", "https://acme.example/" + "x" * 500),
        ("custom_domain", "https://app.acme.example"),
        ("custom_domain", "app.acme.example/path"),
        ("custom_domain", "app.acme.example:443"),
        ("custom_domain", "app.acme.example."),
        ("custom_domain", "localhost"),
        ("custom_domain", "127.0.0.1"),
        ("custom_domain", "-a.example"),
        ("custom_domain", "a..example"),
        ("custom_domain", "*.acme.example"),
        ("custom_domain", f"{'a' * 64}.example"),
        ("logo_dark_key", "../secret.png"),
        ("logo_light_key", "https://evil.example/x.png"),
        ("favicon_key", f"{'0' * 64}.html"),
        ("version", 0),
        ("version", 2**31),
    ],
)
def test_bad_values_are_rejected(api: TestClient, field: str, value: object) -> None:
    # httpx cannot encode a lone surrogate, so the body is plain ASCII JSON.
    response = api.put(
        f"{ADMIN}/draft",
        content=json.dumps(FULL | {"version": None, field: value}),
        headers={"content-type": "application/json"},
    )

    assert error_code(response) == (422, "invalid_request")
    assert set(response.json()["error"]["fields"]) == {field}


def test_a_save_must_name_every_value(api: TestClient) -> None:
    """A page that forgets a value must not clear it."""
    response = api.put(f"{ADMIN}/draft", json={})

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {*FULL, "version"}


def test_colours_and_host_names_get_lower_case(api: TestClient) -> None:
    draft = save(api, accent="#FFEEDD", custom_domain="App.Acme.Example")

    assert (draft["accent"], draft["custom_domain"]) == ("#ffeedd", "app.acme.example")


def test_a_low_contrast_is_rejected(api: TestClient) -> None:
    body = FULL | {"version": None, "accent": "#ffffff"}

    response = api.put(f"{ADMIN}/draft", json=body | {"accent_ink": "#777777"})

    assert error_code(response) == (422, "low_contrast")
    assert set(response.json()["error"]["fields"]) == {"accent", "accent_ink"}
    assert api.put(f"{ADMIN}/draft", json=body | {"accent_ink": "#767676"}).status_code == 200


def test_a_draft_cannot_name_a_file_that_nobody_uploaded(api: TestClient) -> None:
    key, missing = upload(api, png()), f"{'0' * 64}.png"
    body = FULL | {"version": None, "logo_dark_key": key, "favicon_key": missing}

    response = api.put(f"{ADMIN}/draft", json=body)

    assert error_code(response) == (422, "unknown_asset")
    assert set(response.json()["error"]["fields"]) == {"favicon_key"}
    assert api.get(ADMIN).json()["draft"] is None


def test_a_save_asks_storage_without_a_database_connection(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls
) -> None:
    """Storage can be slow. The check must not keep a connection or read a file."""
    app = create_app(make_settings(database_url=database_urls.app))
    calls: list[tuple[str, int]] = []

    class SlowStorage:
        def _add(self, name: str) -> None:
            calls.append((name, app.state.database._engine.pool.checkedout()))

        async def exists(self, key: str) -> bool:
            self._add("exists")
            return True

        async def get(self, key: str) -> bytes | None:
            self._add("get")
            return b"file"

    app.state.storage = SlowStorage()
    with TestClient(app) as client:
        client.auth = signed(**STAFF)
        save(client, logo_dark_key=f"{'1' * 64}.png", favicon_key=f"{'2' * 64}.svg")

    assert calls == [("exists", 0), ("exists", 0)]


def test_only_a_new_file_is_checked(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = upload(api, png())
    draft = save(api, logo_dark_key=key)

    async def no_read(*args: object) -> None:
        pytest.fail("storage was read")

    monkeypatch.setattr("prooflead.storage.S3Storage.exists", no_read)
    save(api, draft["version"], logo_dark_key=key, favicon_key=key)


# Publish and restore


def test_publish_changes_the_public_brand(api: TestClient, visitor: Visitor) -> None:
    draft = save(api)

    published = publish(api, draft["version"])

    assert published["id"] == draft["id"]
    assert published["status"] == "published"
    assert published["published_at"]
    assert visitor.get(PUBLIC).json() == public_part(FULL)
    overview = api.get(ADMIN).json()
    assert (overview["published"], overview["draft"]) == (published, None)
    assert [item["product_name"] for item in overview["archived"]] == ["ProofLead"]


def test_publish_needs_the_draft_that_the_page_shows(api: TestClient, visitor: Visitor) -> None:
    response = api.post(f"{ADMIN}/publish", json={"version": 1})
    assert error_code(response) == (409, "version_conflict")
    first = save(api)
    save(api, first["version"], product_name="Not seen")

    response = api.post(f"{ADMIN}/publish", json={"version": first["version"]})

    assert error_code(response) == (409, "version_conflict")
    assert visitor.get(PUBLIC).json() == public_part(FIRST)


def test_only_one_of_many_publishes_at_one_time_wins(
    api: TestClient, visitor: Visitor, database_urls: DatabaseUrls
) -> None:
    version = save(api)["version"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(
            pool.map(lambda _: api.post(f"{ADMIN}/publish", json={"version": version}), range(5))
        )

    assert sorted(item.status_code for item in responses) == [200] + [409] * 4
    assert visitor.get(PUBLIC).json() == public_part(FULL)
    assert len(api.get(ADMIN).json()["archived"]) == 1
    assert [row["action"] for row in audit_rows(database_urls)] == [
        "brand.draft.save",
        "brand.publish",
    ]


def test_restore_publishes_an_old_brand_as_a_new_version(api: TestClient, visitor: Visitor) -> None:
    published = publish(api, save(api)["version"])
    draft = save(api, product_name="Work in progress")
    old = api.get(ADMIN).json()["archived"][0]

    response = api.post(f"{ADMIN}/{old['id']}/restore")

    assert response.status_code == 200
    restored = response.json()
    assert restored["id"] not in (old["id"], published["id"])
    assert restored["version"] > draft["version"]
    assert visitor.get(PUBLIC).json() == public_part(FIRST)
    overview = api.get(ADMIN).json()
    assert (overview["published"], overview["draft"]) == (restored, draft)
    assert [item["id"] for item in overview["archived"]] == [published["id"], old["id"]]


def test_only_an_archived_brand_can_be_restored(api: TestClient) -> None:
    draft = save(api)
    published = api.get(ADMIN).json()["published"]

    for brand_id in (uuid.uuid4(), draft["id"], published["id"]):
        assert error_code(api.post(f"{ADMIN}/{brand_id}/restore")) == (404, "not_found")


# Assets


def test_a_published_asset_is_public(api: TestClient, visitor: Visitor) -> None:
    key = upload(api, SVG)
    publish(api, save(api, logo_dark_key=key)["version"])

    response = visitor.get(f"{PUBLIC}/assets/{key}")

    assert response.status_code == 200
    assert key == f"{hashlib.sha256(response.content).hexdigest()}.svg"
    assert b"script" not in response.content
    assert b"onload" not in response.content
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize("field", ["logo_dark_key", "logo_light_key", "favicon_key"])
def test_an_asset_is_public_only_after_its_brand_is(
    api: TestClient, visitor: Visitor, field: str
) -> None:
    key = upload(api, png())
    path = f"{PUBLIC}/assets/{key}"
    assert error_code(visitor.get(path)) == (404, "not_found")
    draft = save(api, **{field: key})
    assert visitor.get(path).status_code == 404
    preview = api.get(f"{ADMIN}/assets/{key}")
    assert (preview.status_code, preview.headers["content-type"]) == (200, "image/png")
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert preview.headers["content-security-policy"].startswith("default-src 'none'")
    assert preview.headers["cache-control"] == "private, no-store"

    publish(api, draft["version"])
    assert visitor.get(path).status_code == 200

    # The old brand still uses the asset, for example in an email.
    publish(api, save(api)["version"])
    assert visitor.get(path).status_code == 200


@pytest.mark.parametrize(
    "key",
    [
        "../secret",
        "..%2Fsecret",
        "%2e%2e%2fsecret",
        "..%5Csecret",
        "a.png",
        "0" * 64,
        f"{'0' * 64}.html",
        f"{'0' * 64}.png%0a",
        f"{'0' * 64}.png%00",
        f"{'0' * 64}.png",
    ],
)
def test_a_bad_asset_key_is_not_found(api: TestClient, visitor: Visitor, key: str) -> None:
    assert error_code(visitor.get(f"{PUBLIC}/assets/{key}")) == (404, "not_found")
    assert error_code(api.get(f"{ADMIN}/assets/{key}")) == (404, "not_found")


def test_the_type_comes_from_the_bytes(api: TestClient) -> None:
    response = api.post(f"{ADMIN}/assets", content=png(), headers={"content-type": "image/svg+xml"})
    assert response.json()["content_type"] == "image/png"

    response = api.post(
        f"{ADMIN}/assets",
        content=b"<html><script>alert(1)</script></html>",
        headers={"content-type": "image/png", "content-disposition": 'filename="logo.png"'},
    )
    assert error_code(response) == (422, "invalid_image")


def test_a_file_over_512_kb_is_rejected(api: TestClient, database_urls: DatabaseUrls) -> None:
    exact = png() + bytes(512 * 1024 - len(png()))

    assert error_code(api.post(f"{ADMIN}/assets", content=exact + b"x")) == (413, "file_too_large")
    upload(api, exact)
    assert len(audit_rows(database_urls)) == 1


async def test_the_upload_stops_at_the_limit(app: FastAPI) -> None:
    """The body has no end and a false length. The service must stop the read."""
    chunks = 0
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        nonlocal chunks
        chunks += 1
        assert chunks < 20, "the service reads too much"
        return {"type": "http.request", "body": bytes(64 * 1024), "more_body": True}

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": f"{ADMIN}/assets",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"authorization", f"Bearer {sign(claims(**STAFF))}".encode()),
            (b"content-length", b"10"),
        ],
    }
    await app(scope, receive, send)

    assert sent[0]["status"] == 413


# Audit


def test_each_change_writes_one_audit_row(api: TestClient, database_urls: DatabaseUrls) -> None:
    key = upload(api, png())
    first = save(api, logo_dark_key=key)
    second = save(api, first["version"], product_name="Second")
    publish(api, second["version"])
    old = api.get(ADMIN).json()["archived"][0]
    restored = api.post(f"{ADMIN}/{old['id']}/restore").json()

    rows = audit_rows(database_urls)

    assert [(row["action"], row["target"]) for row in rows] == [
        ("brand.asset.upload", key),
        ("brand.draft.save", first["id"]),
        ("brand.draft.save", first["id"]),
        ("brand.publish", first["id"]),
        ("brand.restore", restored["id"]),
    ]
    assert {(row["actor_id"], row["staff_role"]) for row in rows} == {("staff-1", "superadmin")}
    names = [
        ((row["before"] or {}).get("product_name"), row["after"]["product_name"])
        for row in rows[1:]
    ]
    assert names == [
        (None, "Acme Leads"),
        ("Acme Leads", "Second"),
        ("ProofLead", "Second"),
        ("Second", "ProofLead"),
    ]


async def test_the_audit_chain_stays_good(database_urls: DatabaseUrls, api: TestClient) -> None:
    publish(api, save(api)["version"])

    database = Database(database_urls.app)
    try:
        async with database.session(SUPERADMIN) as session:
            result = await verify_chain(session)
    finally:
        await database.dispose()

    assert result.ok
