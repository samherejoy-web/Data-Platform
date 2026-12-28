import base64
import hashlib
import hmac
import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict
from typing import Annotated, Any

import jwt
import pytest
from conftest import PUBLIC_KEY, At, DatabaseUrls, claims, new_key_pair, sign
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.types import Message, Scope
from starlette.websockets import WebSocket, WebSocketDisconnect

from prooflead.app import create_app
from prooflead.auth import current, require_account, require_staff
from prooflead.config import Settings
from prooflead.db import AccessContext, Role, StaffRole
from prooflead.logging import configure_logging

# The specification, written again here. The check does not trust the list in the code.
# The webhooks have the signature of the payment provider: see test_payments.py.
# The document of the public API has no data of a customer.
OPEN_PATHS = ("/health", "/v1/brand/public", "/v1/webhooks", "/api/v1/openapi.json")
BAD_JSON: dict[str, Any] = {"content": "{bad", "headers": {"content-type": "application/json"}}


def bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


def part(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def hs256_with_the_public_key() -> str:
    # PyJWT refuses to make this token, so the test builds it.
    signed = part(b'{"alg":"HS256","typ":"JWT"}') + "." + part(json.dumps(claims()).encode())
    mac = hmac.new(PUBLIC_KEY.encode(), signed.encode(), hashlib.sha256).digest()
    return f"{signed}.{part(mac)}"


def add_probe_routes(app: FastAPI) -> None:
    @app.get("/probe/current")
    async def who(ctx: Annotated[AccessContext, Depends(current)]) -> dict[str, object]:
        return asdict(ctx)

    @app.get("/probe/account", dependencies=[Depends(require_account())])
    async def any_member() -> None: ...

    @app.get("/probe/billing", dependencies=[Depends(require_account(Role.owner, Role.billing))])
    async def billing() -> None: ...

    @app.get("/probe/superadmin")
    async def superadmin(
        ctx: Annotated[AccessContext, Depends(require_staff(StaffRole.superadmin))],
    ) -> str:
        return ctx.user_id

    @app.get("/probe/staff", dependencies=[Depends(require_staff())])
    async def any_staff() -> None: ...


@pytest.fixture
def app(make_settings: Callable[..., Settings]) -> FastAPI:
    app = create_app(make_settings(token_public_key=PUBLIC_KEY))
    add_probe_routes(app)
    return app


def get(client: TestClient, path: str, **changes: object) -> Any:
    return client.get(path, headers=bearer(sign(claims(**changes))))


def assert_unauthorized(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/probe/current", headers=headers)

    assert response.status_code == 401, response.text
    # One answer for each cause, so that it does not help an attacker.
    assert response.json() == {
        "error": {"code": "unauthorized", "message": "Sign in to continue.", "fields": {}}
    }


def test_a_valid_token_passes(client: TestClient) -> None:
    response = get(client, "/probe/current")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "user_id": "user-1",
        "account_id": "a",
        "role": "member",
        "staff": None,
        "mfa": False,
        "sole": False,
        "view": False,
    }


def test_a_staff_token_needs_no_account(client: TestClient) -> None:
    response = get(client, "/probe/current", acc=None, role=None, staff="finance", mfa=True)

    assert response.status_code == 200, response.text
    assert (response.json()["account_id"], response.json()["staff"]) == (None, "finance")


@pytest.mark.parametrize(
    "changes",
    [
        # The clocks of two servers can differ by five seconds.
        {"iat": At(-62), "exp": At(-2)},
        {"iat": At(3), "exp": At(63)},
        {"iat": At(0.5, float), "exp": At(30.5, float)},
    ],
    ids=["just-expired", "issued-just-ahead", "fractions"],
)
def test_small_clock_differences_pass(client: TestClient, changes: dict[str, At]) -> None:
    assert get(client, "/probe/current", **changes).status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "other-web"},
        {"iss": ...},
        {"aud": "other-core"},
        {"aud": ["prooflead-core", "other-core"]},
        {"aud": ...},
        {"iat": At(-120), "exp": At(-60)},
        {"exp": At(600)},
        {"iat": At(0), "exp": At(61)},
        {"iat": At(30), "exp": At(90)},
        {"nbf": At(30)},
        {"iat": ...},
        {"exp": ...},
        {"iat": At(0, str)},
        {"exp": At(60, str)},
        {"exp": float("inf")},
        {"iat": float("nan")},
        {"jti": ...},
        {"jti": ""},
        {"jti": 1},
        {"sub": ...},
        {"sub": ""},
        {"sub": 1},
        {"sub": "a\x00b"},
        {"mfa": ...},
        {"mfa": None},
        {"mfa": "false"},
        {"mfa": 1},
        {"acc": 1},
        {"acc": ""},
        {"acc": "a\x00b"},
        {"acc": None},
        {"role": None},
        {"role": "root"},
        {"role": ["owner"]},
        {"staff": "root"},
        {"staff": True},
    ],
    ids=repr,
)
def test_bad_claims_are_rejected(client: TestClient, changes: dict[str, object]) -> None:
    assert_unauthorized(client, bearer(sign(claims(**changes))))


# Each case makes its token when the test runs. An old token would hide the fault.
@pytest.mark.parametrize(
    "headers",
    [
        lambda: {},
        lambda: {"authorization": ""},
        lambda: {"authorization": "Bearer"},
        lambda: {"authorization": "Bearer not.a.token"},
        lambda: {"authorization": f"Basic {sign(claims())}"},
        lambda: {"authorization": sign(claims())},
        lambda: bearer(jwt.encode(claims(), None, algorithm="none")),
        lambda: bearer(hs256_with_the_public_key()),
        lambda: bearer(sign(claims(), new_key_pair()[0])),
    ],
    ids=["none", "empty", "no-token", "junk", "basic", "bare", "alg-none", "hs256", "other-key"],
)
def test_bad_tokens_are_rejected(client: TestClient, headers: Callable[[], dict[str, str]]) -> None:
    assert_unauthorized(client, headers())


def test_without_a_public_key_no_token_passes(make_settings: Callable[..., Settings]) -> None:
    app = create_app(make_settings(token_public_key=""))
    add_probe_routes(app)

    with TestClient(app) as client:
        assert_unauthorized(client, bearer(sign(claims())))


def test_the_log_does_not_show_the_token_or_the_cause(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()  # The capture of this test must get the log.
    token = sign(claims(aud="other-core"))

    assert_unauthorized(client, bearer(token))

    out = capsys.readouterr().out
    assert '"message": "request"' in out
    assert '"status": 401' in out
    _, payload, signature = token.split(".")
    for secret in (token, payload, signature):
        assert secret not in out
    assert "audience" not in out.lower()


@pytest.mark.parametrize(
    ("role", "status"), [("owner", 200), ("billing", 200), ("admin", 403), ("member", 403)]
)
def test_require_account_checks_the_role(client: TestClient, role: str, status: int) -> None:
    assert get(client, "/probe/billing", role=role).status_code == status


def test_require_account_needs_an_account(client: TestClient) -> None:
    assert get(client, "/probe/account").status_code == 200

    response = get(client, "/probe/account", acc=None, role=None, staff="superadmin", mfa=True)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    ("staff", "mfa", "status", "code"),
    [
        ("superadmin", True, 200, None),
        ("superadmin", False, 403, "mfa_required"),
        ("support", True, 403, "forbidden"),
        # The role check comes first. Two-factor login does not help this person.
        ("support", False, 403, "forbidden"),
        (None, True, 403, "forbidden"),
    ],
)
def test_require_staff(
    client: TestClient, staff: str | None, mfa: bool, status: int, code: str | None
) -> None:
    response = get(client, "/probe/superadmin", staff=staff, mfa=mfa)

    assert response.status_code == status, response.text
    if code:
        assert response.json()["error"]["code"] == code


def test_require_staff_without_roles_takes_any_staff(client: TestClient) -> None:
    assert get(client, "/probe/staff", staff="compliance", mfa=True).status_code == 200
    assert get(client, "/probe/staff", staff=None, mfa=True).status_code == 403
    assert get(client, "/probe/staff", staff="compliance", mfa=False).status_code == 403


@pytest.mark.parametrize("require", [require_account, require_staff])
def test_the_role_checks_need_a_token(
    app: FastAPI, require: Callable[[], Callable[..., object]]
) -> None:
    app.add_api_route("/probe/new", lambda: None, dependencies=[Depends(require())])

    with TestClient(app) as client:
        assert client.get("/probe/new").status_code == 401


def is_open(path: str) -> bool:
    return any(path == item or path.startswith(f"{item}/") for item in OPEN_PATHS)


def websocket_is_refused(client: TestClient, url: str) -> bool:
    try:
        with client.websocket_connect(url):
            return False
    except WebSocketDisconnect as closed:
        return closed.code == 1008


def routes_open_without_a_token(app: FastAPI) -> list[str]:
    """The routes that let in a request with no token. The body of each request is bad."""
    found = []
    with TestClient(app) as client:
        # app.routes holds each included router as one item. This function opens them.
        for route in iter_route_contexts(app.routes):
            path = route.path or ""
            if is_open(path):
                continue
            url = route.path_format or path
            for name in route.param_convertors or {}:
                url = url.replace(f"{{{name}}}", str(uuid.uuid4()))
            if isinstance(route.original_route, APIWebSocketRoute):
                if not websocket_is_refused(client, url):
                    found.append(path)
            elif path == "/mcp":
                if client.post(url, **BAD_JSON).status_code != 401:
                    found.append(path)
            # A new kind of route, for example a mount, needs its own check here.
            elif not isinstance(route.original_route, APIRoute):
                found.append(path)
            else:
                found.extend(
                    f"{method} {path}"
                    for method in sorted(route.methods or ())
                    if client.request(method, url, **BAD_JSON).status_code != 401
                )
    return found


@pytest.fixture
def real_app(make_settings: Callable[..., Settings]) -> FastAPI:
    return create_app(make_settings())


def add_routes_without_a_check(app: FastAPI) -> None:
    inner = APIRouter(prefix="/inner")
    inner.add_api_route("/{item_id}", lambda item_id: None, methods=["DELETE"])
    outer = APIRouter(prefix="/v1/outer")
    outer.include_router(inner)
    app.include_router(outer)

    @app.websocket("/v1/socket")
    async def socket(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.close()


def test_all_routes_need_a_token(real_app: FastAPI) -> None:
    paths = {route.path for route in iter_route_contexts(real_app.routes)}

    assert {"/health/live", "/v1/views", "/v1/views/{view_id}"} <= paths
    assert routes_open_without_a_token(real_app) == []


def test_the_route_check_finds_an_open_route() -> None:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)  # No token check.
    add_routes_without_a_check(app)

    assert routes_open_without_a_token(app) == [
        "DELETE /v1/outer/inner/{item_id}",
        "/v1/socket",
    ]


def test_a_new_route_is_closed_without_a_dependency(real_app: FastAPI) -> None:
    add_routes_without_a_check(real_app)

    assert routes_open_without_a_token(real_app) == []


def test_a_websocket_with_a_token_passes(real_app: FastAPI) -> None:
    add_routes_without_a_check(real_app)

    with TestClient(real_app) as client:
        with client.websocket_connect("/v1/socket", headers=bearer(sign(claims()))) as socket:
            assert socket.receive()["type"] == "websocket.close"


async def test_the_body_is_not_read_without_a_token(real_app: FastAPI) -> None:
    reads: list[None] = []
    sent: list[Message] = []

    async def receive() -> Message:
        reads.append(None)
        return {"type": "http.request", "body": b"{bad", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/views",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    await real_app(scope, receive, send)

    assert sent[0]["status"] == 401
    assert b"x-request-id" in dict(sent[0]["headers"])
    assert reads == []


@pytest.mark.parametrize(
    "path",
    ["/nothing", "/healthz", "/health-check", "/v1/brand/publicity", "/v1/brand", "/v1/views/"],
)
def test_an_unknown_path_needs_a_token(client: TestClient, path: str) -> None:
    response = client.get(path, follow_redirects=False)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    assert response.headers["x-request-id"]


@pytest.mark.parametrize("path", ["/health/nothing", "/v1/brand/public/logo"])
def test_an_open_path_needs_no_token(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_a_root_path_does_not_open_a_route(real_app: FastAPI) -> None:
    add_routes_without_a_check(real_app)

    # The router removes the root path before it matches. The token check must do the same.
    with TestClient(real_app, root_path="/health") as client:
        assert client.delete("/health/v1/outer/inner/1").status_code == 401


@pytest.fixture
def views(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls
) -> Iterator[TestClient]:
    settings = make_settings(database_url=database_urls.app, token_public_key=PUBLIC_KEY)
    with TestClient(create_app(settings)) as client:
        yield client


def test_a_signed_token_reaches_the_views_of_its_account(views: TestClient) -> None:
    body = {"name": "US founders", "filters": {}, "columns": []}

    created = views.post("/v1/views", json=body, headers=bearer(sign(claims())))

    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == "user-1"
    assert get(views, "/v1/views").json() == [created.json()]
    assert get(views, "/v1/views", acc="b").json() == []
