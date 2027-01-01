"""The sign-in of an assistant, with a real database and the client of the official SDK."""

import base64
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest
import test_api
import test_centres
import test_index
import test_load
import test_search
from conftest import run_as
from fastapi import FastAPI
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AuthorizationCode, RefreshToken, TokenError
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata
from pydantic import AnyUrl
from test_api import EMAIL, SALES, Door

from prooflead.api import oauth
from prooflead.api.mcp import make_manager

kit = test_load.kit
index = test_index.index
api = test_search.api
fresh_snapshots = test_search.fresh_snapshots
door = test_api.door
columns = test_centres.columns

APP = "https://app.example"
BACK = "https://assistant.example/back"
VERIFIER = "v" * 50
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
OWNER = {"role": "owner"}


@asynccontextmanager
async def mcp_server(app: FastAPI) -> AsyncIterator[None]:
    """The start and the stop must be in one task, so a fixture cannot do this."""
    app.state.mcp = make_manager()
    async with app.state.mcp.run():
        yield


class Flow:
    """An assistant that does each step on its own, so that a test can change one of them."""

    def __init__(self, door: Door) -> None:
        self.door, self.http = door, door.api.http

    async def register(self, *addresses: str, name: str = "Helper", **more: Any) -> httpx2.Response:
        body = {"client_name": name, "redirect_uris": list(addresses or (BACK,))}
        return await self.http.post("/oauth/register", json=body | more)

    async def client(self, *addresses: str, **more: Any) -> str:
        answer = await self.register(*addresses, **more)
        assert answer.status_code == 201, answer.text
        return str(answer.json()["client_id"])

    async def ask(
        self, client: str, headers: dict[str, str] | None = None, **more: Any
    ) -> httpx2.Response:
        values = {
            "client_id": client, "response_type": "code", "redirect_uri": BACK, "state": "s 1",
            "code_challenge": CHALLENGE, "code_challenge_method": "S256",
            "resource": f"{APP}/mcp", "scope": "search reveal",
        } | more  # fmt: skip
        return await self.http.get(
            "/oauth/authorize",
            params={k: v for k, v in values.items() if v is not None},
            headers=headers,
        )

    async def request(self, client: str, **more: Any) -> str:
        answer = await self.ask(client, **more)
        assert answer.status_code == 302, answer.text
        to = answer.headers["location"]
        assert to.startswith(f"{APP}/connect?request="), to
        return str(to.partition("=")[2])

    async def allow(self, request: str, body: Any = None, **who: Any) -> httpx2.Response:
        return await self.door.api.call(
            "POST", f"/v1/connections/requests/{request}/allow",
            body or {"scopes": ["search"]}, **(OWNER | who),
        )  # fmt: skip

    async def code(self, client: str, body: Any = None, who: Any = None, **more: Any) -> str:
        answer = await self.allow(await self.request(client, **more), body, **(who or {}))
        assert answer.status_code == 200, answer.text
        return query(answer.json()["url"])["code"]

    async def token(self, client: str, **values: Any) -> httpx2.Response:
        return await self.http.post("/oauth/token", data={"client_id": client} | values)

    async def trade(self, client: str, code: str, **more: Any) -> httpx2.Response:
        values = {"code": code, "redirect_uri": BACK, "code_verifier": VERIFIER} | more
        return await self.token(client, grant_type="authorization_code", **values)

    async def renew(self, client: str, refresh: str, **more: Any) -> httpx2.Response:
        return await self.token(client, grant_type="refresh_token", refresh_token=refresh, **more)

    async def connect(self, body: Any = None, who: Any = None) -> tuple[str, dict[str, Any]]:
        client = await self.client()
        answer = await self.trade(client, await self.code(client, body, who))
        assert answer.status_code == 200, answer.text
        return client, answer.json()

    async def mcp(self, token: str | None, call: Any = LIST) -> httpx2.Response:
        headers = {"accept": "application/json, text/event-stream"}
        if token:
            headers["authorization"] = f"Bearer {token}"
        async with mcp_server(self.door.api.app):
            return await self.http.post("/mcp", json=call, headers=headers)

    async def works(self, tokens: dict[str, Any]) -> bool:
        return (await self.mcp(tokens["access_token"])).status_code == 200

    async def stops(self) -> list[str]:
        return [
            one["reason"]
            for one in await self.door.kit.all(
                "SELECT reason FROM core.audit_log WHERE action = 'connection.stop' ORDER BY id"
            )
        ]

    async def run(self, statement: str) -> None:
        await run_as(self.door.kit.urls.superuser, statement)


def query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query))


def fault(answer: httpx2.Response) -> tuple[int, str]:
    return answer.status_code, answer.json()["error"]


@pytest.fixture
def flow(door: Door) -> Flow:
    return Flow(door)


async def test_the_official_client_signs_in_and_uses_the_tools(flow: Flow) -> None:
    await flow.door.people(1)
    answers: list[str] = []

    class Store:
        tokens: Any = None
        client: Any = None

        async def get_tokens(self) -> Any:
            return self.tokens

        async def set_tokens(self, tokens: Any) -> None:
            self.tokens = tokens

        async def get_client_info(self) -> Any:
            return self.client

        async def set_client_info(self, client_info: Any) -> None:
            self.client = client_info

    async def open_browser(url: str) -> None:
        # The browser goes to our server, and then the person clicks "Allow".
        page = await flow.http.get(url.removeprefix(APP))
        request = query(page.headers["location"])["request"]
        body = {"scopes": ["search", "reveal"], "daily_credits": 5}
        answers.append((await flow.allow(request, body)).json()["url"])

    async def come_back() -> AuthorizationCodeResult:
        got = query(answers[-1])
        return AuthorizationCodeResult(code=got["code"], state=got["state"], iss=got["iss"])

    store = Store()
    auth = OAuthClientProvider(
        server_url=f"{APP}/mcp",
        client_metadata=OAuthClientMetadata(
            client_name="Official client", redirect_uris=[AnyUrl("http://localhost:4000/callback")]
        ),
        storage=store,
        redirect_handler=open_browser,
        callback_handler=come_back,
    )
    async with (
        mcp_server(flow.door.api.app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(flow.door.api.app), auth=auth) as http,
        Client(streamable_http_client(f"{APP}/mcp", http_client=http)) as client,
    ):
        found = await client.call_tool("search_contacts", {"filters": SALES})
        assert not found.is_error, found.content
        [person] = found.structured_content["rows"]  # type: ignore[index]
        values = {
            "contact_id": person["id"], "fields": [EMAIL], "request_id": "one", "max_credits": 1,
        }  # fmt: skip
        paid = await client.call_tool("check_contact", values)
        assert not paid.is_error, paid.content
    assert await flow.door.charged() == 1
    assert store.tokens.scope == "reveal search"
    assert len(answers) == 1
    [row] = await flow.door.kit.all("SELECT DISTINCT user_id FROM core.credit_ledger"
                                    " WHERE kind = 'charge'")  # fmt: skip
    assert row["user_id"].startswith("key:")


async def test_a_program_finds_the_sign_in(flow: Flow) -> None:
    for token in (None, "plc_wrong"):
        refused = await flow.mcp(token)
        assert refused.status_code == 401
        about = refused.headers["www-authenticate"]
        where = f"{APP}/.well-known/oauth-protected-resource/mcp"
        assert f'resource_metadata="{where}"' in about
        assert ('error="invalid_token"' in about) is (token is not None)
    resource = (await flow.http.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert resource["resource"] == f"{APP}/mcp"
    assert resource["authorization_servers"] == [f"{APP}/oauth"]
    server = (await flow.http.get("/.well-known/oauth-authorization-server/oauth")).json()
    assert server["issuer"] == f"{APP}/oauth"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    # The public API has only keys.
    plain = await flow.http.get("/api/v1/credits")
    assert plain.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "address",
    [
        "http://assistant.example/back", "https://a:b@assistant.example/", "javascript:alert(1)",
        "https://assistant.example/#part", "http://localhost.assistant.example/",
        "https://assistant.example/" + "a" * 2000,
    ],
)  # fmt: skip
async def test_a_registration_needs_safe_addresses(flow: Flow, address: str) -> None:
    assert fault(await flow.register(address)) == (400, "invalid_redirect_uri")
    assert fault(await flow.register(BACK, address)) == (400, "invalid_redirect_uri")


async def test_a_registration_gets_and_stores_no_secret(flow: Flow) -> None:
    answer = await flow.register(
        token_endpoint_auth_method="client_secret_post", contacts=["x" * 9]
    )
    assert answer.json()["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in answer.json()
    [row] = await flow.door.kit.all("SELECT metadata FROM core.oauth_clients")
    assert not {"client_secret", "contacts"} & set(row["metadata"])


async def test_one_address_cannot_register_without_a_limit(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth, "NEW_CLIENTS", 2)
    body = {"redirect_uris": [BACK]}

    async def register(address: str) -> int:
        headers = {"x-forwarded-for": address}
        return (await flow.http.post("/oauth/register", json=body, headers=headers)).status_code

    assert [await register("1.2.3.4") for _ in range(3)] == [201, 201, 429]
    # The visitor can write all values but the last one.
    assert await register("9.9.9.9, 1.2.3.4") == 429
    assert await register("1.2.3.5") == 201
    assert (await flow.http.post("/oauth/register", content=b"x" * 70_000)).status_code == 413


async def test_one_visitor_cannot_block_an_assistant_for_others(
    flow: Flow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth, "OPEN_REQUESTS", 2)
    client, other = await flow.client(), await flow.client()

    async def ask(address: str, client: str = client) -> str:
        answer = await flow.ask(client, headers={"x-forwarded-for": address})
        return query(answer.headers["location"]).get("error", "")

    late = "temporarily_unavailable"
    assert [await ask("1.2.3.4") for _ in range(3)] == ["", "", late]
    # The limit counts the requests of the visitor for all assistants.
    assert await ask("1.2.3.4", other) == late
    assert await ask("1.2.3.5") == ""


async def test_an_unknown_address_gets_no_answer(flow: Flow) -> None:
    client = await flow.client()
    for more in ({"redirect_uri": "https://other.example/"}, {"client_id": "no"}):
        answer = await flow.ask(client, **more)
        assert answer.status_code == 400
        assert "location" not in answer.headers


@pytest.mark.parametrize(
    ("more", "error"),
    [
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"),
        ({"scope": "search export"}, "invalid_scope"),
        ({"response_type": "token"}, "unsupported_response_type"),
    ],
)
async def test_a_wrong_request_goes_back_with_an_error(
    flow: Flow, more: dict[str, Any], error: str
) -> None:
    answer = await flow.ask(await flow.client(), **more)
    to = answer.headers["location"]
    assert to.startswith(BACK)
    got = query(to)
    assert (got["error"], got["state"], got["iss"]) == (error, "s 1", f"{APP}/oauth")


async def test_a_local_program_can_change_its_port(flow: Flow) -> None:
    client = await flow.client("http://localhost/callback", "http://127.0.0.1/callback")
    for address in ("http://localhost:51234/callback", "http://127.0.0.1:1/callback"):
        await flow.request(client, redirect_uri=address)
    for address in ("http://localhost:1/other", "http://[::1]:1/callback"):
        assert (await flow.ask(client, redirect_uri=address)).status_code == 400


async def test_the_person_sees_the_assistant_and_its_address(flow: Flow) -> None:
    client = await flow.client(name="Good\u202e Helper\n")
    path = f"/v1/connections/requests/{await flow.request(client)}"
    seen = (await flow.door.api.call("GET", path, acc=None, role=None)).json()
    assert seen == {
        "name": "Good Helper", "address": "https://assistant.example", "this_computer": False,
        "scopes": ["search", "reveal"],
    }  # fmt: skip
    assert (await flow.http.get(path)).status_code == 401
    assert (await flow.door.api.call("GET", path + "x")).status_code == 410


async def test_who_can_allow_a_connection(flow: Flow) -> None:
    client = await flow.client()
    request = await flow.request(client)
    for role in ("member", "billing"):
        assert (await flow.allow(request, role=role)).status_code == 403
    spend = {"scopes": ["reveal"], "daily_credits": 5}
    assert (await flow.allow(request, spend, role="admin")).json()["error"]["code"] == "owner_only"
    assert (await flow.allow(request, {"scopes": ["export"]})).status_code == 422
    assert (await flow.allow(request, {"scopes": []})).status_code == 422
    # A refused try does not use up the request.
    assert (await flow.allow(request, role="admin")).status_code == 200
    # One decision for each request.
    assert (await flow.allow(request)).status_code == 410


async def test_a_refusal_goes_to_the_assistant(flow: Flow) -> None:
    client = await flow.client()
    request = await flow.request(client)
    answer = await flow.door.api.call("POST", f"/v1/connections/requests/{request}/refuse")
    got = query(answer.json()["url"])
    assert got == {"error": "access_denied", "state": "s 1", "iss": f"{APP}/oauth"}
    assert (await flow.allow(request)).status_code == 410


async def test_an_old_request_ends(flow: Flow) -> None:
    request = await flow.request(await flow.client())
    await flow.run("UPDATE core.oauth_requests SET ends_at = now() - interval '1 second'")
    assert (await flow.allow(request)).status_code == 410


async def test_a_code_needs_its_own_assistant_and_its_secret(flow: Flow) -> None:
    client, other = await flow.client(), await flow.client()
    code = await flow.code(client)
    assert fault(await flow.trade(other, code)) == (400, "invalid_grant")
    assert fault(await flow.trade(client, code, code_verifier="w" * 50)) == (400, "invalid_grant")
    wrong = await flow.trade(client, code, redirect_uri="https://assistant.example/other")
    assert wrong.status_code == 400
    assert (await flow.trade(client, code)).status_code == 200


async def test_a_code_works_one_time_and_a_short_time(flow: Flow) -> None:
    client = await flow.client()
    code = await flow.code(client)
    tokens = (await flow.trade(client, code)).json()
    assert await flow.works(tokens)
    assert fault(await flow.trade(client, code)) == (400, "invalid_grant")
    # Somebody has a copy of the code, so the tokens also stop.
    assert not await flow.works(tokens)
    assert await flow.stops() == ["code_used_again"]
    late = await flow.code(client)
    await flow.run("UPDATE core.oauth_requests SET code_ends_at = now() - interval '1 second'")
    assert fault(await flow.trade(client, late)) == (400, "invalid_grant")


async def test_a_code_or_token_that_another_request_used_first_is_refused(flow: Flow) -> None:
    # The library reads the value and then uses it. A second request can come between the two.
    provider = flow.door.api.app.state.oauth.provider
    client = await provider.get_client(await flow.client())
    code = AuthorizationCode(
        code="used", scopes=["search"], expires_at=0, client_id=client.client_id,
        code_challenge=CHALLENGE, redirect_uri=AnyUrl(BACK), redirect_uri_provided_explicitly=True,
    )  # fmt: skip
    with pytest.raises(TokenError) as first:
        await provider.exchange_authorization_code(client, code)
    token = RefreshToken(token="used", client_id=client.client_id, scopes=["search"])
    with pytest.raises(TokenError) as second:
        await provider.exchange_refresh_token(client, token, ["search"])
    assert (first.value.error, second.value.error) == ("invalid_grant", "invalid_grant")


async def test_a_token_opens_only_the_mcp_server(flow: Flow) -> None:
    _, tokens = await flow.connect()
    assert await flow.works(tokens)
    for path in ("/api/v1/credits", "/v1/credits", "/v1/api-keys"):
        headers = {"authorization": f"Bearer {tokens['access_token']}"}
        assert (await flow.http.get(path, headers=headers)).status_code == 401, path
    # A refresh token is not an access token.
    assert (await flow.mcp(tokens["refresh_token"])).status_code == 401
    await flow.run("UPDATE core.oauth_tokens SET ends_at = now() WHERE kind = 'access'")
    assert not await flow.works(tokens)


async def test_we_store_only_hashes(flow: Flow) -> None:
    client = await flow.client()
    request = await flow.request(client)
    code = query((await flow.allow(request)).json()["url"])["code"]
    tokens = (await flow.trade(client, code)).json()
    text = ""
    for table in ("oauth_clients", "oauth_requests", "oauth_tokens", "api_keys", "audit_log"):
        rows = await flow.door.kit.all(f"SELECT to_jsonb(t)::text AS row FROM core.{table} t")  # noqa: S608
        text += "".join(one["row"] for one in rows)
    for secret in (request, code, tokens["access_token"], tokens["refresh_token"]):
        assert secret not in text


async def test_a_refresh_token_changes_with_each_use(flow: Flow) -> None:
    client, first = await flow.connect({"scopes": ["search", "reveal"]})
    second = (await flow.renew(client, first["refresh_token"], scope="search")).json()
    assert second["scope"] == "search"
    assert second["refresh_token"] != first["refresh_token"]
    more = await flow.renew(client, second["refresh_token"], scope="search export")
    assert fault(more) == (400, "invalid_scope")
    assert fault(await flow.renew(await flow.client(), second["refresh_token"])) == (
        400, "invalid_grant",
    )  # fmt: skip
    # The answer did not arrive, so the assistant asks again.
    again = (await flow.renew(client, first["refresh_token"])).json()
    assert await flow.works(again) and await flow.works(second)


async def test_a_second_use_of_an_old_refresh_token_stops_the_connection(flow: Flow) -> None:
    client, first = await flow.connect()
    second = (await flow.renew(client, first["refresh_token"])).json()
    await flow.run("UPDATE core.oauth_tokens SET used_at = used_at - interval '1 minute'")
    assert fault(await flow.renew(client, first["refresh_token"])) == (400, "invalid_grant")
    assert not await flow.works(second)
    assert fault(await flow.renew(client, second["refresh_token"])) == (400, "invalid_grant")
    assert await flow.stops() == ["refresh_token_used_again"]


async def test_the_scopes_and_the_limits_apply(flow: Flow) -> None:
    [person] = await flow.door.people(1)
    _, tokens = await flow.connect({"scopes": ["search"]})
    values = {"contact_id": person, "fields": [EMAIL], "request_id": "1", "max_credits": 1}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "check_contact", "arguments": values}}  # fmt: skip
    answer = await flow.mcp(tokens["access_token"], call)
    assert "scope_missing" in answer.text
    assert await flow.door.charged() == 0


async def test_the_list_of_keys_shows_and_removes_a_connection(flow: Flow) -> None:
    key = await flow.door.make("search")
    _, tokens = await flow.connect()
    listed = (await flow.door.api.call("GET", "/v1/api-keys", **OWNER)).json()
    assert {(one["name"], one["connection"]) for one in listed} == {
        ("Helper", True), ("Test key", False),
    }  # fmt: skip
    [one] = [one for one in listed if one["connection"]]
    assert (await flow.door.api.call("GET", "/v1/api-keys", acc="b", **OWNER)).json() == []
    path = f"/v1/api-keys/{one['id']}"
    assert (await flow.door.api.call("DELETE", path, **OWNER)).status_code == 204
    assert not await flow.works(tokens)
    assert (await flow.door.call(key, "GET", "/credits")).status_code == 200


async def test_a_new_approval_replaces_the_old_connection(flow: Flow) -> None:
    client, first = await flow.connect()
    second = (await flow.trade(client, await flow.code(client))).json()
    assert await flow.works(second) and not await flow.works(first)
    # A different person has a different connection.
    third = (await flow.trade(client, await flow.code(client, who={"sub": "user-2"}))).json()
    assert await flow.works(second) and await flow.works(third)


async def test_a_connection_gives_no_alert_for_a_new_address(flow: Flow) -> None:
    # The servers of an assistant change their addresses often.
    _, tokens = await flow.connect()
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    body = call | {"params": {"name": "list_fields", "arguments": {}}}
    async with mcp_server(flow.door.api.app):
        for address in ("1.2.3.4", "1.2.3.5"):
            headers = {
                "authorization": f"Bearer {tokens['access_token']}",
                "accept": "application/json, text/event-stream",
                "x-forwarded-for": address,
            }
            answer = await flow.http.post("/mcp", json=body, headers=headers)
            assert answer.status_code == 200, answer.text
    calls = await flow.door.kit.all("SELECT address_digest, new_address FROM core.api_calls")
    assert [tuple(one.values()) for one in calls] == [(None, False)] * 2


async def test_an_assistant_can_sign_out(flow: Flow) -> None:
    client, tokens = await flow.connect()
    other = await flow.client()
    values = {"token": tokens["refresh_token"]}
    await flow.http.post("/oauth/revoke", data=values | {"client_id": other})
    assert await flow.works(tokens)
    await flow.http.post("/oauth/revoke", data=values | {"client_id": client})
    assert not await flow.works(tokens)


async def test_a_connection_stops_when_the_person_leaves(flow: Flow) -> None:
    system = {"sub": oauth.TEAM_PAGE, "acc": None, "role": None}
    path, api = "/v1/connections/stop", flow.door.api
    key = await flow.door.make("search")
    _, mine = await flow.connect()
    _, other = await flow.connect(who={"sub": "user-2"})
    body = {"account": "a", "user": "user-1"}
    for who in (OWNER, {"acc": None, "role": None}, {"sub": oauth.TEAM_PAGE}):
        assert (await api.call("POST", path, body, **who)).status_code == 403
    assert (await api.call("POST", path, body | {"account": "b"}, **system)).status_code == 204
    assert await flow.works(mine)
    assert (await api.call("POST", path, body, **system)).status_code == 204
    assert not await flow.works(mine) and await flow.works(other)
    # A key belongs to the team, so it stays until the team is gone.
    assert (await flow.door.call(key, "GET", "/credits")).status_code == 200
    assert (await api.call("POST", path, {"account": "a"}, **system)).status_code == 204
    assert not await flow.works(other)
    assert (await flow.door.call(key, "GET", "/credits")).status_code == 401
    assert await flow.stops() == ["member_left", "team_deleted", "team_deleted"]


async def test_old_rows_go_away(flow: Flow) -> None:
    unused = await flow.client()
    client, tokens = await flow.connect()
    await flow.request(unused)
    await flow.run("UPDATE core.oauth_clients SET created_at = now() - interval '2 days'")
    await flow.run("UPDATE core.api_keys SET created_at = now() - interval '2 days'")
    await oauth.remove_old(flow.door.api.app.state.database)
    assert await flow.works(tokens)
    clients = await flow.door.kit.all("SELECT id FROM core.oauth_clients")
    assert [one["id"] for one in clients] == [client]
    # Nobody used the connection for a long time.
    await flow.run("UPDATE core.oauth_tokens SET ends_at = now()")
    await oauth.remove_old(flow.door.api.app.state.database)
    assert (await flow.door.api.call("GET", "/v1/api-keys", **OWNER)).json() == []


@pytest.mark.parametrize("app", ["", "http://app.example"])
def test_an_unsafe_address_has_no_sign_in(app: str) -> None:
    assert oauth.make_server(None, object(), app) is None  # type: ignore[arg-type]
