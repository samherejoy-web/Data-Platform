"""The sign-in of an assistant with OAuth 2.1, for the MCP server only.

The routes and the checks of the protocol are in the MCP library. This module keeps the assistants,
the requests, the codes and the tokens. An approved connection is a row of core.api_keys, so
`api.keys` applies the limits.
"""

import asyncio
import hashlib
import logging
import re
import secrets
import uuid
from dataclasses import dataclass, replace
from typing import Annotated, Any
from urllib.parse import urlsplit

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.revoke import RevocationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    IdentityAssertionParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import cors_middleware, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import RequestBodyLimitMiddleware
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl, BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, request_response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from prooflead.api import keys
from prooflead.api.keys import ApiKey, KeyIn, ScopeName
from prooflead.audit import record
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database
from prooflead.delivery.service import staff_rights
from prooflead.errors import ApiError
from prooflead.jobs import WORKER
from prooflead.rates.models import Count

log = logging.getLogger("prooflead.api")

ACCESS, REFRESH = "plc_", "plr_"
# No tool of the MCP server makes a file, so a connection does not get the scope "export".
SCOPES = [ScopeName.search.value, ScopeName.reveal.value]
REQUEST_MINUTES = 10
CODE_SECONDS = 60
ACCESS_SECONDS = 3600
REFRESH_DAYS = 30
# An assistant that did not get the answer sends the same refresh token again.
GRACE_SECONDS = 30
# These limits are for one address. Many persons use one assistant, and its servers have few
# addresses. All persons of an office can also have one address.
NEW_CLIENTS = 100
OPEN_REQUESTS = 200
MAX_BODY = 64 * 1024
MAX_ADDRESSES = 10
MAX_TEXT = 2000
# The web app signs a token with this name when a person leaves a team. No user has this ID.
TEAM_PAGE = "system:team"

_LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}
_CHALLENGE = re.compile("[A-Za-z0-9_-]{43}")
_UUID = re.compile("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

_CLIENT = text("SELECT metadata FROM core.oauth_clients WHERE id = :id")
_NEW_CLIENTS = text(
    "SELECT count(*) FROM core.oauth_clients"
    " WHERE address_digest = :address AND created_at > now() - interval '1 hour'"
)
_ADD_CLIENT = text(
    "INSERT INTO core.oauth_clients (id, metadata, address_digest)"
    " VALUES (:id, CAST(:metadata AS jsonb), :address)"
)
_OPEN_REQUESTS = text(
    "SELECT count(*) FROM core.oauth_requests"
    " WHERE address_digest = :address AND decided_at IS NULL AND ends_at > now()"
)
_ADD_REQUEST = text(
    "INSERT INTO core.oauth_requests (digest, client_id, redirect_uri, redirect_given, state,"
    " challenge, scopes, address_digest, ends_at) VALUES (:digest, :client, :redirect, :given,"
    " :state, :challenge, CAST(:scopes AS text[]), :address,"
    " now() + make_interval(mins => :minutes))"
)
_REQUEST = text(
    "SELECT r.client_id, r.redirect_uri, r.state, r.scopes, r.ends_at, c.metadata"
    " FROM core.oauth_requests r JOIN core.oauth_clients c ON c.id = r.client_id"
    " WHERE r.digest = :digest AND r.decided_at IS NULL AND r.ends_at > now() FOR UPDATE OF r"
)
_REFUSE = text("UPDATE core.oauth_requests SET decided_at = now() WHERE digest = :digest")
_ALLOW = text(
    "UPDATE core.oauth_requests SET decided_at = now(), key_id = :key, code_digest = :code,"
    " scopes = CAST(:scopes AS text[]), code_ends_at = now() + make_interval(secs => :seconds)"
    " WHERE digest = :digest"
)
_OLD_ONES = text(
    "UPDATE core.api_keys SET removed_at = now() WHERE account_id = :account"
    " AND created_by = :user AND client_id = :client AND removed_at IS NULL"
)
_CODE = text(
    "SELECT r.key_id, k.account_id, r.redirect_uri, r.redirect_given, r.challenge, r.scopes,"
    " extract(epoch FROM r.code_ends_at)::float AS ends, r.code_used_at IS NOT NULL AS used"
    " FROM core.oauth_requests r JOIN core.api_keys k ON k.id = r.key_id"
    " WHERE r.code_digest = :digest AND r.client_id = :client AND k.removed_at IS NULL"
)
_USE_CODE = text(
    "UPDATE core.oauth_requests SET code_used_at = now() WHERE code_digest = :digest"
    " AND code_used_at IS NULL AND code_ends_at > now() RETURNING key_id"
)
_TOKEN = text(
    "SELECT t.key_id, k.account_id, t.scopes, extract(epoch FROM t.ends_at)::bigint AS ends,"
    " t.used_at < now() - make_interval(secs => :grace) AS old"
    " FROM core.oauth_tokens t JOIN core.api_keys k ON k.id = t.key_id"
    " WHERE t.digest = :digest AND t.kind = :kind AND k.client_id = :client"
    " AND k.removed_at IS NULL"
)
_USE_REFRESH = text(
    "UPDATE core.oauth_tokens SET used_at = coalesce(used_at, now()) WHERE digest = :digest"
    " AND kind = 'refresh' AND ends_at > now()"
    " AND (used_at IS NULL OR used_at >= now() - make_interval(secs => :grace)) RETURNING key_id"
)
_ADD_TOKENS = text(
    "INSERT INTO core.oauth_tokens (digest, key_id, kind, scopes, ends_at) VALUES"
    " (:access, :key, 'access', CAST(:scopes AS text[]), now() + make_interval(secs => :seconds)),"
    " (:refresh, :key, 'refresh', CAST(:all AS text[]), now() + make_interval(days => :days))"
)
_FIND = text(
    "SELECT k.id, k.account_id, t.scopes, k.daily_records, k.daily_credits, k.suspended_at"
    " FROM core.oauth_tokens t JOIN core.api_keys k ON k.id = t.key_id"
    " WHERE t.digest = :digest AND t.kind = 'access' AND t.ends_at > now()"
    " AND k.removed_at IS NULL"
)
_STOP_ONE = text(
    "UPDATE core.api_keys SET removed_at = now() WHERE id = :key AND removed_at IS NULL"
    " RETURNING account_id"
)
# Without a user, the team is gone, so its keys also stop.
_STOP_MEMBER = text(
    "UPDATE core.api_keys SET removed_at = now() WHERE account_id = :account"
    " AND removed_at IS NULL AND (CAST(:user AS text) IS NULL"
    " OR (created_by = :user AND client_id IS NOT NULL)) RETURNING id"
)


class RequestOut(BaseModel):
    """What the person sees before the decision."""

    name: str
    # The place that gets the answer. The name comes from the assistant, so it can be false.
    address: str
    this_computer: bool
    scopes: list[ScopeName]


class AllowIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: set[ScopeName] = Field(min_length=1)
    daily_credits: Count | None = None


class DecidedOut(BaseModel):
    """The address of the assistant, with the code or the refusal."""

    url: str


class StopIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: Annotated[str, Field(min_length=1, max_length=200)]
    user: Annotated[str, Field(min_length=1, max_length=200)] | None = None


def _digest(value: str) -> bytes:
    # Each value has 256 random bits, so a fast hash without salt is sufficient.
    return hashlib.sha256(value.encode()).digest()


def _shown_name(client: OAuthClientInformationFull, address: str) -> str:
    # A character that is not visible can turn the text around.
    name = "".join(one for one in client.client_name or "" if one.isprintable()).strip()
    return name[:100] or (urlsplit(address).hostname or "Assistant")[:100]


def _is_loopback(address: AnyUrl) -> bool:
    return address.scheme == "http" and address.host in _LOOPBACK


def _good_address(address: AnyUrl) -> bool:
    if address.username or address.password or address.fragment is not None:
        return False
    if len(str(address)) > MAX_TEXT:
        return False
    return (address.scheme == "https" and bool(address.host)) or _is_loopback(address)


class _Client(OAuthClientInformationFull):
    """A program on the computer of the person takes a free port at each start (RFC 8252, 7.3)."""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is not None and _is_loopback(redirect_uri) and _good_address(redirect_uri):
            for known in self.redirect_uris or []:
                same = (known.host, known.path, known.query) == (
                    redirect_uri.host, redirect_uri.path, redirect_uri.query,
                )  # fmt: skip
                if _is_loopback(known) and same:
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


async def _stop(session: AsyncSession, key: uuid.UUID, reason: str) -> None:
    account = await session.scalar(_STOP_ONE, {"key": key})
    if account is not None:
        log.warning("connection stopped", extra={"key_id": str(key), "reason": reason})
        ctx = replace(WORKER, account_id=account)
        await record(session, ctx, "connection.stop", f"api_key:{key}", None, None, reason)


@dataclass(frozen=True)
class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """The part of the OAuth server that the MCP library calls."""

    database: Database
    app: str
    address: bytes = b""

    @property
    def resource(self) -> str:
        return f"{self.app}/mcp"

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if not _UUID.fullmatch(client_id):
            return None
        async with self.database.session(WORKER) as session:
            found = await session.scalar(_CLIENT, {"id": client_id})
        return None if found is None else _Client.model_validate(found)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        addresses = client_info.redirect_uris or []
        if not 0 < len(addresses) <= MAX_ADDRESSES or not all(map(_good_address, addresses)):
            raise RegistrationError(
                "invalid_redirect_uri", "Use https addresses, or http with localhost."
            )
        # PKCE protects the code. So the client needs no secret, and we store none.
        client_info.token_endpoint_auth_method = "none"  # noqa: S105 - the name of a method
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        client_info.scope = " ".join(SCOPES)
        # Only these values have a use. The others can be large, and nobody examines them.
        used = {
            "client_id", "client_id_issued_at", "client_name", "redirect_uris", "scope",
            "grant_types", "response_types", "token_endpoint_auth_method",
        }  # fmt: skip
        client_info.client_name = (client_info.client_name or "")[:200] or None
        stored = client_info.model_dump_json(include=used, exclude_none=True)
        values = {"id": client_info.client_id, "metadata": stored.replace("\\u0000", "")}
        async with self.database.session(WORKER) as session:
            await session.execute(_ADD_CLIENT, values | {"address": self.address})

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", f"Use the resource {self.resource}.")
        if not _CHALLENGE.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "The code_challenge must be of S256.")
        if params.state and (len(params.state) > MAX_TEXT or "\0" in params.state):
            raise AuthorizeError("invalid_request", "The state is not valid.")
        request = secrets.token_urlsafe(32)
        async with self.database.session(WORKER) as session:
            count = await session.scalar(_OPEN_REQUESTS, {"address": self.address})
            full = (count or 0) >= OPEN_REQUESTS
        # The errors of the library are frozen. An error in the block of a session becomes a
        # FrozenInstanceError, so each of them comes after the block.
        if full:
            raise AuthorizeError("temporarily_unavailable", "Try again later.")
        async with self.database.session(WORKER) as session:
            await session.execute(
                _ADD_REQUEST,
                {
                    "digest": _digest(request),
                    "client": client.client_id,
                    "redirect": str(params.redirect_uri),
                    "given": params.redirect_uri_provided_explicitly,
                    "state": params.state,
                    "challenge": params.code_challenge,
                    "scopes": params.scopes or SCOPES,
                    "address": self.address,
                    "minutes": REQUEST_MINUTES,
                },
            )
        return f"{self.app}/connect?request={request}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        values = {"digest": _digest(authorization_code), "client": client.client_id}
        async with self.database.session(WORKER) as session:
            row = (await session.execute(_CODE, values)).one_or_none()
            if row is not None and row.used:
                # Somebody else has the code, so its tokens are not safe.
                await _stop(session, row.key_id, "code_used_again")
                row = None
        if row is None:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=row.scopes,
            expires_at=row.ends,
            client_id=str(client.client_id),
            code_challenge=row.challenge,
            redirect_uri=AnyUrl(row.redirect_uri),
            redirect_uri_provided_explicitly=row.redirect_given,
            resource=self.resource,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        async with self.database.session(WORKER) as session:
            key = await session.scalar(_USE_CODE, {"digest": _digest(authorization_code.code)})
            if key is not None:
                scopes = authorization_code.scopes
                return await _issue(session, key, scopes, scopes)
        raise TokenError("invalid_grant", "authorization code does not exist")

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        row = await self._load(client, refresh_token, "refresh")
        if row is None:
            return None
        return RefreshToken(
            token=refresh_token, client_id=str(client.client_id), scopes=row.scopes,
            expires_at=row.ends, resource=self.resource,
        )  # fmt: skip

    async def _load(self, client: OAuthClientInformationFull, token: str, kind: str) -> Any:
        values = {
            "digest": _digest(token), "client": client.client_id, "kind": kind,
            "grace": GRACE_SECONDS,
        }  # fmt: skip
        async with self.database.session(WORKER) as session:
            row = (await session.execute(_TOKEN, values)).one_or_none()
            if row is not None and row.old:
                # Two programs have this token, and one of them is not the assistant.
                await _stop(session, row.key_id, "refresh_token_used_again")
                return None
        return row

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        values = {"digest": _digest(refresh_token.token), "grace": GRACE_SECONDS}
        async with self.database.session(WORKER) as session:
            key = await session.scalar(_USE_REFRESH, values)
            if key is not None:
                return await _issue(session, key, scopes, refresh_token.scopes)
        raise TokenError("invalid_grant", "refresh token does not exist")

    async def load_access_token(self, token: str) -> AccessToken | None:
        # Only the route /revoke calls this. The MCP server uses `find`.
        async with self.database.session(WORKER) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT k.client_id, t.scopes FROM core.oauth_tokens t"
                        " JOIN core.api_keys k ON k.id = t.key_id"
                        " WHERE t.digest = :digest AND t.kind = 'access'"
                    ),
                    {"digest": _digest(token)},
                )
            ).one_or_none()
        if row is None:
            return None
        return AccessToken(token=token, client_id=row.client_id, scopes=row.scopes)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        async with self.database.session(WORKER) as session:
            key = await session.scalar(
                text("SELECT key_id FROM core.oauth_tokens WHERE digest = :digest"),
                {"digest": _digest(token.token)},
            )
            if key is not None:
                await _stop(session, key, "assistant_signed_out")

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        raise TokenError("unsupported_grant_type", "This grant is not available.")


async def _issue(
    session: AsyncSession, key: uuid.UUID, scopes: list[str], all_scopes: list[str]
) -> OAuthToken:
    access, refresh = ACCESS + secrets.token_urlsafe(32), REFRESH + secrets.token_urlsafe(32)
    values = {
        "key": key, "access": _digest(access), "refresh": _digest(refresh), "scopes": scopes,
        "all": all_scopes, "seconds": ACCESS_SECONDS, "days": REFRESH_DAYS,
    }  # fmt: skip
    await session.execute(_ADD_TOKENS, values)
    return OAuthToken(
        access_token=access, expires_in=ACCESS_SECONDS, scope=" ".join(scopes),
        refresh_token=refresh,
    )  # fmt: skip


async def find(database: Database, token: str) -> ApiKey | None:
    """The connection of an access token, or None."""
    if not token.startswith(ACCESS) or len(token) > 200:
        return None
    async with database.session(WORKER) as session:
        row = (await session.execute(_FIND, {"digest": _digest(token)})).one_or_none()
    return None if row is None else keys.from_row(row, connection=True)


# The decision of the person


async def _open_request(session: AsyncSession, request: str) -> Any:
    row = (await session.execute(_REQUEST, {"digest": _digest(request)})).one_or_none()
    if row is None:
        raise ApiError(
            410, "request_ended", "This request has ended. Start again in your assistant."
        )
    return row


def _shown(row: Any) -> RequestOut:
    address = AnyUrl(row.redirect_uri)
    parts = urlsplit(row.redirect_uri)
    return RequestOut(
        name=_shown_name(_Client.model_validate(row.metadata), row.redirect_uri),
        address=f"{parts.scheme}://{parts.netloc}",
        this_computer=_is_loopback(address),
        scopes=row.scopes,
    )


async def read_request(database: Database, request: str) -> RequestOut:
    async with database.session(WORKER) as session:
        return _shown(await _open_request(session, request))


async def refuse(database: Database, issuer: str, request: str) -> DecidedOut:
    async with database.session(WORKER) as session:
        row = await _open_request(session, request)
        await session.execute(_REFUSE, {"digest": _digest(request)})
    return DecidedOut(
        url=construct_redirect_uri(
            row.redirect_uri, error="access_denied", state=row.state, iss=issuer
        )
    )


async def allow(
    session: AsyncSession, ctx: AccessContext, issuer: str, request: str, body: AllowIn
) -> DecidedOut:
    """Makes the connection of this account, and gives the code to the assistant."""
    async with staff_rights(session):
        row = await _open_request(session, request)
    if not body.scopes <= set(row.scopes):
        raise ApiError(422, "scope_missing", "The assistant did not ask for this right.")
    shown = _shown(row)
    async with staff_rights(session):
        # The same person connects the same assistant again. The old connection has no use.
        await session.execute(
            _OLD_ONES, {"account": ctx.account_id, "user": ctx.user_id, "client": row.client_id}
        )
    made = await keys.add(
        session,
        ctx,
        KeyIn(name=shown.name, scopes=body.scopes, daily_credits=body.daily_credits),
        # Nobody gets the token of this row, so only OAuth opens it.
        secrets.token_urlsafe(32),
        client=row.client_id,
    )
    code = secrets.token_urlsafe(32)
    async with staff_rights(session):
        await session.execute(
            _ALLOW,
            {
                "digest": _digest(request), "key": made.id, "code": _digest(code),
                "scopes": sorted(body.scopes), "seconds": CODE_SECONDS,
            },
        )  # fmt: skip
        await session.execute(
            text(
                "UPDATE core.oauth_clients SET approved_at = coalesce(approved_at, now())"
                " WHERE id = :id"
            ),
            {"id": row.client_id},
        )
    return DecidedOut(
        url=construct_redirect_uri(row.redirect_uri, code=code, state=row.state, iss=issuer)
    )


async def stop_member(database: Database, body: StopIn) -> None:
    """A person left the team or lost the right. Without a person, the team is gone."""
    ctx = replace(WORKER, user_id=TEAM_PAGE, account_id=body.account)
    async with database.session(ctx) as session:
        for one in (await session.scalars(_STOP_MEMBER, body.model_dump())).all():
            reason = "member_left" if body.user else "team_deleted"
            await record(session, ctx, "connection.stop", f"api_key:{one}", None, None, reason)


async def remove_old(database: Database) -> None:
    async with database.session(WORKER) as session:
        for statement in (
            # The digest of a used refresh token stays, so that a second use is visible.
            "DELETE FROM core.oauth_tokens WHERE ends_at < now()",
            "DELETE FROM core.oauth_requests WHERE ends_at < now() - interval '1 day'",
            "UPDATE core.api_keys k SET removed_at = now() WHERE client_id IS NOT NULL"
            " AND removed_at IS NULL AND created_at < now() - interval '1 day'"
            " AND NOT EXISTS (SELECT FROM core.oauth_tokens t WHERE t.key_id = k.id)",
            "DELETE FROM core.oauth_clients c WHERE approved_at IS NULL"
            " AND created_at < now() - interval '1 day'"
            " AND NOT EXISTS (SELECT FROM core.api_keys k WHERE k.client_id = c.id)",
        ):
            await session.execute(text(statement))


async def tidy(database: Database, seconds: float = 3600) -> None:
    """Removes the old requests, tokens and assistants, again and again."""
    while True:
        try:
            await remove_old(database)
        except Exception as error:
            log.error("old connections stay", extra={"error": type(error).__name__})
        await asyncio.sleep(seconds)


# The routes


class _WithIssuer:
    """Adds `iss` to each answer for the assistant (RFC 9207)."""

    def __init__(self, app: ASGIApp, issuer: str, own_page: str) -> None:
        self.app, self.issuer, self.own_page = app, issuer, own_page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def add(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                to = headers.get("location")
                if to and not to.startswith(self.own_page):
                    headers["location"] = construct_redirect_uri(to, iss=self.issuer)
            await send(message)

        await self.app(scope, receive, add)


class Server:
    """The OAuth server of one address of the app."""

    def __init__(self, database: Database, cipher: ContactCipher, app: str) -> None:
        self.app = app.rstrip("/")
        self.issuer = f"{self.app}/oauth"
        self.cipher = cipher
        self.provider = Provider(database, self.app)
        scopes = " ".join(SCOPES)
        where = f"{self.app}/.well-known/oauth-protected-resource/mcp"
        self.challenge = f'Bearer resource_metadata="{where}", scope="{scopes}"'

    def _provider_for(self, request: Request) -> Provider:
        """The limits need the address of the visitor."""
        address = keys.network(request) or "unknown"
        return replace(self.provider, address=self.cipher.digest("oauth_address", address))

    async def _authorize(self, request: Request) -> Response:
        return await AuthorizationHandler(self._provider_for(request)).handle(request)

    async def _register(self, request: Request) -> Response:
        provider = self._provider_for(request)
        async with self.provider.database.session(WORKER) as session:
            count = await session.scalar(_NEW_CLIENTS, {"address": provider.address})
        if (count or 0) >= NEW_CLIENTS:
            return JSONResponse(
                {"error": "too_many_requests", "error_description": "Try again later."},
                status_code=429,
                headers={"Retry-After": "3600"},
            )
        options = ClientRegistrationOptions(
            enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
        )
        return await RegistrationHandler(provider, options).handle(request)

    def routes(self) -> list[Route]:
        def at(path: str) -> AnyHttpUrl:
            return AnyHttpUrl(self.issuer + path)

        def post(path: str, handler: Any) -> Route:
            app = RequestBodyLimitMiddleware(
                cors_middleware(handler, ["POST", "OPTIONS"]), MAX_BODY
            )
            return Route(f"/oauth{path}", app, methods=["POST", "OPTIONS"])

        about = OAuthMetadata(
            issuer=at(""),
            authorization_endpoint=at("/authorize"),
            token_endpoint=at("/token"),
            registration_endpoint=at("/register"),
            revocation_endpoint=at("/revoke"),
            scopes_supported=SCOPES,
            grant_types_supported=["authorization_code", "refresh_token"],
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
            code_challenge_methods_supported=["S256"],
            authorization_response_iss_parameter_supported=True,
        )
        client = ClientAuthenticator(self.provider)
        authorize = RequestBodyLimitMiddleware(
            _WithIssuer(
                request_response(self._authorize),
                self.issuer,
                f"{self.app}/connect?",
            ),
            MAX_BODY,
        )
        return [
            Route(
                "/.well-known/oauth-authorization-server/oauth",
                cors_middleware(MetadataHandler(about).handle, ["GET", "OPTIONS"]),
                methods=["GET", "OPTIONS"],
            ),
            *create_protected_resource_routes(
                AnyHttpUrl(self.provider.resource), [at("")], SCOPES, "Contacts"
            ),
            Route("/oauth/authorize", authorize, methods=["GET", "POST"]),
            post("/token", TokenHandler(self.provider, client).handle),
            post("/register", self._register),
            post("/revoke", RevocationHandler(self.provider, client).handle),
        ]


def make_server(database: Database, cipher: ContactCipher | None, app: str) -> Server | None:
    """None if the app has no safe address. Then only keys open the MCP server."""
    parts = urlsplit(app)
    safe = parts.scheme == "https" or parts.hostname in _LOOPBACK
    return Server(database, cipher, app) if app and safe and cipher else None
