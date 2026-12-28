"""The company logos: the safe copy, the upload and the record page."""

import io
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
import test_index
import test_load
import test_search
from PIL import Image
from test_filters import rule
from test_index import Index
from test_load import ASHA, Kit, Memory
from test_search import Api, load

from prooflead.companies import logos
from prooflead.companies.logos import NoLogo, copy_new, fetch, small

kit = test_load.kit
index = test_index.index
api = test_search.api
fresh_snapshots = test_search.fresh_snapshots
FIRST = uuid.UUID(int=0)
STAFF = {"acc": None, "role": None, "staff": "superadmin", "mfa": True}


def picture(size: int = 300) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (size, size), "red").save(output, "PNG")
    return output.getvalue()


def client(answer: Any) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(answer))


async def stream(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def public(host: str) -> list[str]:
    return ["93.184.215.14"]


@pytest.fixture(autouse=True)
async def clear(kit: Kit, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(test_load.HEADERS, "Logo", "logo_url")


@pytest.mark.parametrize(
    "url",
    [
        "http://a.example/x.png",
        "https://a.example:8443/x.png",
        "https://user@a.example/x.png",
        "file:///etc/passwd",
        "https:///x",
        "no address",
    ],
)
async def test_an_unsafe_address_is_never_opened(url: str) -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("a request went out")

    async with client(answer) as http:
        with pytest.raises(NoLogo):
            await fetch(http, url, public)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",  # noqa: S104
        "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "64:ff9b::a00:1", "2002:a00:1::",
        "224.0.0.1",
    ],
)  # fmt: skip
async def test_a_private_server_is_never_opened(address: str) -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("a request went out")

    async def resolve(host: str) -> list[str]:
        return ["93.184.215.14", address]

    async with client(answer) as http:
        with pytest.raises(NoLogo):
            await fetch(http, "https://a.example/x.png", resolve)


async def test_the_request_goes_to_the_examined_address() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.url.path == "/old":
            return httpx2.Response(302, headers={"location": "https://b.example/new?v=1"})
        return httpx2.Response(200, content=stream(b"image"))

    async with client(answer) as http:
        assert await fetch(http, "https://a.example/old", public) == b"image"
    assert [one.url.host for one in seen] == ["93.184.215.14"] * 2
    assert [one.headers["host"] for one in seen] == ["a.example", "b.example"]
    assert seen[1].extensions["sni_hostname"] == "b.example"


async def test_a_redirect_to_a_private_server_stops() -> None:
    async def resolve(host: str) -> list[str]:
        return ["10.0.0.1"] if host == "in.example" else ["93.184.215.14"]

    def answer(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["host"] == "a.example"
        return httpx2.Response(302, headers={"location": "https://in.example/"})

    async with client(answer) as http:
        with pytest.raises(NoLogo):
            await fetch(http, "https://a.example/", resolve)


async def test_a_large_answer_stops() -> None:
    async with client(lambda _: httpx2.Response(200, content=stream(b"x" * 600_000))) as http:
        with pytest.raises(NoLogo):
            await fetch(http, "https://a.example/", public)


def test_an_image_gets_small() -> None:
    data, extension = small(picture())
    with Image.open(io.BytesIO(data)) as image:
        assert (extension, image.size) == ("png", (logos.SIDE, logos.SIDE))


async def test_a_copied_logo_is_in_the_search(index: Index, api: Api, kit: Kit) -> None:
    storage = Memory()
    api.app.state.storage = storage
    await load(index, ASHA | {"logo_url": "https://a.example/x.png"})
    calls = 0

    def answer(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(200, content=stream(picture()))

    async with client(answer) as http:
        for _ in range(2):
            assert await copy_new(kit.database, storage, http, FIRST, public) is None  # type: ignore[arg-type]
    assert calls == 1
    [row] = (await api.rows({"columns": ["company_name"]}))["rows"]
    found = await api.call("GET", f"/v1/logos/{row['logo']}")
    assert (found.status_code, found.headers["content-type"]) == (200, "image/png")
    assert "immutable" in found.headers["cache-control"]
    wrong = await api.call("GET", f"/v1/logos/{'0' * 64}.png")
    assert wrong.status_code == 404


async def test_the_logo_of_the_staff_wins(index: Index, api: Api, kit: Kit) -> None:
    storage = Memory()
    api.app.state.storage = storage
    await load(index, ASHA | {"logo_url": "https://a.example/x.png"})
    [company] = await kit.all("SELECT id FROM core.companies")
    path = f"/v1/admin/companies/{company['id']}/logo"

    async def put(**who: Any) -> httpx2.Response:
        from conftest import claims, sign

        headers = {"authorization": f"Bearer {sign(claims(**who))}"}
        return await api.http.put(path, content=picture(50), headers=headers)

    assert (await put()).status_code == 403
    assert (await put(**STAFF | {"staff": "support"})).status_code == 403
    assert (await put(**STAFF)).status_code == 200

    def answer(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("the copy ran")

    async with client(answer) as http:
        await copy_new(kit.database, storage, http, FIRST, public)  # type: ignore[arg-type]
    [row] = (await api.rows({}))["rows"]
    assert row["logo"]
    assert (await api.call("DELETE", path, **STAFF)).status_code == 204
    [row] = (await api.rows({}))["rows"]
    assert row["logo"] is None


# One record, and the filter for one company


async def test_one_record_with_all_columns(index: Index, api: Api) -> None:
    await load(index, ASHA)
    [row] = (await api.rows({}))["rows"]
    found = (await api.call("GET", f"/v1/search/person/records/{row['id']}")).json()
    assert found["values"]["full_name"] == "Asha Rao"
    assert found["values"]["primary_email"].startswith("a•••@")
    company = await api.call("GET", f"/v1/search/company/records/{row['company_id']}")
    assert company.json()["values"]["company_name"] == "Acme Pvt Ltd"
    assert (await api.call("GET", f"/v1/search/person/records/{uuid.uuid4()}")).status_code == 404


async def test_the_people_of_one_company_only(index: Index, api: Api) -> None:
    await load(index, ASHA)
    [row] = (await api.rows({}))["rows"]
    for value, total in ((row["company_id"], 1), (str(uuid.uuid4()), 0)):
        body = {"filters": {"all": [rule("company", "is", value)]}}
        assert (await api.rows(body))["total"] == total
        assert (await api.rows(body, "/v1/search/company"))["total"] == total


async def test_the_staff_finds_a_company_by_its_domain(index: Index, api: Api) -> None:
    await load(index, ASHA)
    found = await api.call("GET", "/v1/admin/companies?domain=ACME.example", **STAFF)
    assert found.json()["name"] == "Acme Pvt Ltd"
    missing = await api.call("GET", "/v1/admin/companies?domain=no.example", **STAFF)
    assert missing.status_code == 404
    assert (await api.call("GET", "/v1/admin/companies?domain=acme.example")).status_code == 403
