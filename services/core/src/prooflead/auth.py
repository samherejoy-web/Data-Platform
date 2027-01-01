"""Who sends a request. The web app signs one short-lived token for each call.

TokenMiddleware checks the token of each request before the application gets it.
So a route is closed by default, and the service does not read a body without a token.
Every failed check gives the same 401 answer. The code does not log the cause or the token.
"""

import re
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any, Self

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette._utils import get_route_path  # The router uses this function.
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from prooflead.api import keys, oauth
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.errors import ApiError, error_response

ISSUER = "prooflead-web"
AUDIENCE = "prooflead-core"
MAX_LIFETIME_SECONDS = 60
CLOCK_TOLERANCE_SECONDS = 5
# These paths, and all paths below them, need no token. A webhook has a signature of its provider.
# An assistant has no token before its sign-in, and the OAuth server checks each of its values.
OPEN_PATHS = (
    "/health", "/v1/brand/public", "/v1/webhooks", "/api/v1/openapi.json", "/oauth",
    "/.well-known/oauth-authorization-server/oauth", "/.well-known/oauth-protected-resource/mcp",
)  # fmt: skip
# Only a key of the public API opens these paths, and it opens no other path.
KEY_PATHS = ("/api/v1", "/mcp")
# The token of a connection opens only this path.
MCP_PATH = ("/mcp",)

# All that a staff member can do in the view as a customer. A new route is closed for it. The
# list has no route that gives a contact value or a file, spends credits, or changes something.
_ENTITY = "(person|company)"
_ONE = "[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
VIEW_READS = (
    ("GET", re.compile(r"/v1/(fields|rates|plans|payments|views|suppression)")),
    ("GET", re.compile(r"/v1/credits(/ledger|/limits)?")),
    ("GET", re.compile(rf"/v1/exports(/{_ONE}(/receipt(/rows)?)?)?")),
    ("GET", re.compile(rf"/v1/bounces/{_ONE}")),
    ("GET", re.compile(rf"/v1/list-audits(/{_ONE})?")),
    ("GET", re.compile(rf"/v1/search/{_ENTITY}/fields")),
    ("GET", re.compile(rf"/v1/search/{_ENTITY}/records/{_ONE}")),
    ("GET", re.compile(rf"/v1/companies/{_ONE}/(tree|signals)")),
    ("GET", re.compile(r"/v1/logos/[0-9a-f]{64}[.][a-z]{3,4}")),
    ("POST", re.compile(rf"/v1/search/{_ENTITY}(/total|/counts)?")),
)
_OPEN_VIEW = text(
    "SELECT EXISTS (SELECT FROM core.view_sessions WHERE user_id = :user AND account_id = :account"
    " AND ended_at IS NULL AND ends_at > now())"
)

# Visible ASCII only. PostgreSQL refuses some other characters.
_Id = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,200}$")]
_Time = Annotated[float, Field(allow_inf_nan=False)]


class _Claims(BaseModel):
    # Strict: a claim of the wrong type is an error, not a value to convert.
    model_config = ConfigDict(strict=True)

    sub: _Id
    jti: _Id
    iat: _Time
    exp: _Time
    mfa: bool
    # True only if the web app knows that no other active superadmin exists.
    sole: bool = False
    # A staff member looks at the screens of the account `acc`.
    view: bool = False
    acc: _Id | None = None
    # A JSON string is never an enum instance, so these two fields are not strict.
    role: Annotated[Role, Field(strict=False)] | None = None
    staff: Annotated[StaffRole, Field(strict=False)] | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        if (self.acc is None) != (self.role is None):
            raise ValueError("an account and a role go together")
        if self.exp - self.iat > MAX_LIFETIME_SECONDS:
            raise ValueError("the lifetime is too long")
        if self.view and (self.acc is None or self.staff is not None or not self.mfa):
            raise ValueError("a view has an account and two-factor login, and no staff rights")
        return self


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized", "Sign in to continue.")


def _read(token: str, key: Ed25519PublicKey) -> _Claims:
    # PyJWT checks the signature, the issuer, the audience and the clock.
    payload = jwt.decode(
        token,
        key,
        algorithms=["EdDSA"],
        issuer=ISSUER,
        audience=AUDIENCE,
        leeway=CLOCK_TOLERANCE_SECONDS,
        options={"require": ["iss", "aud", "sub", "iat", "exp", "jti"], "strict_aud": True},
    )
    return _Claims.model_validate(payload)


def _authenticate(scope: Scope, key: Ed25519PublicKey | None) -> AccessContext | None:
    """The context of a good token, or None."""
    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    if key is None or scheme.lower() != "bearer":
        return None
    try:
        claims = _read(token, key)
    except Exception:
        # A bad token can also cause errors that are not from PyJWT. All of them refuse access.
        return None
    return AccessContext(
        claims.sub, claims.acc, claims.role, claims.staff, claims.mfa, claims.sole, claims.view
    )


def _below(path: str, items: tuple[str, ...]) -> bool:
    # A full segment must match. "/healthz" is not below "/health".
    return any(path == item or path.startswith(f"{item}/") for item in items)


async def _find_key(scope: Scope) -> keys.ApiKey:
    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    key = None
    if scheme.lower() == "bearer":
        database: Database = scope["app"].state.database
        key = await keys.find(database, token.strip())
        if key is None and _below(get_route_path(scope), MCP_PATH):
            key = await oauth.find(database, token.strip())
    if key is None:
        raise ApiError(401, "unauthorized", "This key does not work. Make a key in the settings.")
    return key


def _challenge(scope: Scope) -> str:
    """Tells an assistant where the sign-in is."""
    server: oauth.Server | None = scope["app"].state.oauth
    if server is None or not _below(get_route_path(scope), MCP_PATH):
        return "Bearer"
    sent = "authorization" in Headers(scope=scope)
    return server.challenge + (', error="invalid_token"' if sent else "")


async def _view_fault(scope: Scope, ctx: AccessContext) -> ApiError | None:
    """Why this request cannot go on in the view as a customer."""
    method, path = scope.get("method"), get_route_path(scope)
    if not any(method == name and pattern.fullmatch(path) for name, pattern in VIEW_READS):
        return ApiError(403, "view_only", "You can only look at the pages of this customer.")
    database: Database = scope["app"].state.database
    # Read it for each request, so the end of a view works at once.
    rights = AccessContext(ctx.user_id, None, None, StaffRole.support, True)
    async with database.session(rights) as session:
        values = {"user": ctx.user_id, "account": ctx.account_id}
        if await session.scalar(_OPEN_VIEW, values):
            return None
    return ApiError(403, "view_ended", "The view of this customer has ended.")


class TokenMiddleware:
    """Refuses a request without a good token. It keeps the context in the request state."""

    def __init__(self, app: ASGIApp, key: Ed25519PublicKey | None) -> None:
        self.app = app
        self.key = key

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # "lifespan" is the start and stop of the server. All other types are requests.
        if scope["type"] == "lifespan" or _below(get_route_path(scope), OPEN_PATHS):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and _below(get_route_path(scope), KEY_PATHS):
            try:
                key = await _find_key(scope)
            except ApiError as error:
                refusal = error_response(error.status, error.code, error.message)
                if error.status == 401:
                    refusal.headers["WWW-Authenticate"] = _challenge(scope)
                await refusal(scope, receive, send)
                return
            scope.setdefault("state", {})["api_key"] = key
            await self.app(scope, receive, send)
            return
        ctx = _authenticate(scope, self.key)
        if ctx is None:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})  # Policy violation.
                return
            closed = _unauthorized()
            response = error_response(closed.status, closed.code, closed.message)
            await response(scope, receive, send)
            return
        if ctx.view and (fault := await _view_fault(scope, ctx)) is not None:
            await error_response(fault.status, fault.code, fault.message)(scope, receive, send)
            return
        scope.setdefault("state", {})["access"] = ctx
        await self.app(scope, receive, send)


async def current(request: Request) -> AccessContext:
    # An open path has no context, so this dependency also refuses it.
    ctx: AccessContext | None = getattr(request.state, "access", None)
    if ctx is None:
        raise _unauthorized()
    return ctx


Current = Annotated[AccessContext, Depends(current)]
Dependency = Callable[[AccessContext], Coroutine[Any, Any, AccessContext]]


def require_account(*roles: Role) -> Dependency:
    """Needs an account. With roles, the user must have one of them."""

    async def check(ctx: Current) -> AccessContext:
        if ctx.account_id is None:
            raise ApiError(403, "forbidden", "Select an account first.")
        if roles and ctx.role not in roles:
            raise ApiError(403, "forbidden", "Your role does not allow this.")
        return ctx

    return check


def require_staff(*roles: StaffRole) -> Dependency:
    """Needs a staff role and two-factor login. With no roles, each staff role passes."""

    async def check(ctx: Current) -> AccessContext:
        # The role check comes first: two-factor login does not help the wrong role.
        if ctx.staff is None or (roles and ctx.staff not in roles):
            raise ApiError(403, "forbidden", "Your role does not allow this.")
        if not ctx.mfa:
            raise ApiError(403, "mfa_required", "Use two-factor login to continue.")
        return ctx

    return check


def session_for(access: Callable[..., Coroutine[Any, Any, AccessContext]]) -> Any:
    """A dependency that gives a database session with the rights that `access` returns."""

    async def open_session(
        request: Request, ctx: Annotated[AccessContext, Depends(access)]
    ) -> AsyncIterator[AsyncSession]:
        database: Database = request.app.state.database
        async with database.session(ctx) as session:
            yield session

    # "function" scope commits before the response goes out.
    return Depends(open_session, scope="function")
