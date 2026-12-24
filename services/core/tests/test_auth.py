import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from typing import Annotated, Any

import jwt
import pytest
from conftest import DatabaseUrls, new_key_pair
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.auth import current, require_account, require_staff
from prooflead.config import Settings
from prooflead.db import AccessContext, Role, StaffRole

PRIVATE_KEY, PUBLIC_KEY = new_key_pair()
OPEN_PATHS = ("/health/", "/v1/brand/public")


@dataclass(frozen=True)
class At:
    """A time in seconds from now. The test calculates it when it makes the token."""

    seconds: float
    kind: type = int


def claims(**changes: object) -> dict[str, Any]:
    """The claims of a good token. A change with the value ... removes the claim."""
    now = int(time.time())
    values: dict[str, Any] = {
        "iss": "prooflead-web",
        "aud": "prooflead-core",
        "sub": "user-1",
        "acc": "a",
        "role": "member",
        "staff": None,
        "mfa": False,
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
    }
    for name, value in changes.items():
        values[name] = value.kind(now + value.seconds) if isinstance(value, At) else value
    return {name: value for name, value in values.items() if value is not ...}


def sign(payload: dict[str, Any], key: Ed25519PrivateKey = PRIVATE_KEY) -> str:
    return jwt.encode(payload, key, algorithm="EdDSA")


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


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"authorization": ""},
        {"authorization": "Bearer"},
        {"authorization": "Bearer not.a.token"},
        {"authorization": f"Basic {sign(claims())}"},
        {"authorization": sign(claims())},
        bearer(jwt.encode(claims(), None, algorithm="none")),
        bearer(hs256_with_the_public_key()),
        bearer(sign(claims(), new_key_pair()[0])),
    ],
    ids=["none", "empty", "no-token", "junk", "basic", "bare", "alg-none", "hs256", "other-key"],
)
def test_bad_tokens_are_rejected(client: TestClient, headers: dict[str, str]) -> None:
    assert_unauthorized(client, headers)


@pytest.mark.parametrize("key", ["", "not a key"])
def test_without_a_public_key_no_token_passes(
    make_settings: Callable[..., Settings], key: str
) -> None:
    app = create_app(make_settings(token_public_key=key))
    add_probe_routes(app)

    with TestClient(app) as client:
        assert_unauthorized(client, bearer(sign(claims())))


def test_the_log_does_not_show_the_token_or_the_cause(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    token = sign(claims(aud="other-core"))

    assert_unauthorized(client, bearer(token))

    out = capsys.readouterr().out
    assert token.split(".")[1] not in out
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


def routes_open_without_a_token(app: FastAPI) -> list[str]:
    """The routes that answer a request with no token by a status other than 401."""
    found = []
    with TestClient(app) as client:
        # app.routes holds each included router as one item. This function opens them.
        for route in iter_route_contexts(app.routes):
            path = route.path or ""
            if path.startswith(OPEN_PATHS):
                continue
            # A new kind of route, for example a websocket, needs its own check here.
            if not isinstance(route.original_route, APIRoute):
                found.append(path)
                continue
            url = route.path_format or ""
            for name in route.param_convertors:
                url = url.replace(f"{{{name}}}", str(uuid.uuid4()))
            found.extend(
                f"{method} {path}"
                for method in sorted(route.methods or ())
                if client.request(method, url).status_code != 401
            )
    return found


@pytest.fixture
def real_app(make_settings: Callable[..., Settings]) -> FastAPI:
    return create_app(make_settings(token_public_key=PUBLIC_KEY))


def test_all_routes_need_a_token(real_app: FastAPI) -> None:
    paths = {route.path for route in iter_route_contexts(real_app.routes)}

    assert {"/health/live", "/v1/views", "/v1/views/{view_id}"} <= paths
    assert routes_open_without_a_token(real_app) == []


def test_the_route_check_finds_an_open_route(real_app: FastAPI) -> None:
    inner = APIRouter(prefix="/inner")
    inner.add_api_route("/{item_id}", lambda item_id: None, methods=["DELETE"])
    outer = APIRouter(prefix="/v1/outer")
    outer.include_router(inner)
    real_app.include_router(outer)

    @real_app.websocket("/v1/socket")
    async def socket() -> None: ...

    assert routes_open_without_a_token(real_app) == [
        "DELETE /v1/outer/inner/{item_id}",
        "/v1/socket",
    ]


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
