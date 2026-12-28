"""The opt-out of a person without an account.

The web app sends the link by email, so that only the owner of an address can remove it. The
answers never tell if we have data about a person.
"""

import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from prooflead.auth import Current
from prooflead.control import suppression
from prooflead.control.keys import GLOBAL_KINDS, Hashed, Key, Kind, hash_keys
from prooflead.control.models import Source
from prooflead.control.routes import Cipher
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError

HOURS = 48
# The web app signs a token with this name for its opt-out page. No user has this ID.
PAGE = "system:opt-out"
_ACTOR = AccessContext(PAGE, None, None, StaffRole.compliance, True)
_REASON = "The person confirmed the link of the opt-out page"

# An old row has no use.
_CLEAN = text("DELETE FROM core.opt_outs WHERE created_at < now() - interval '30 days'")
_ADD = text("INSERT INTO core.opt_outs (token_hash, digest) VALUES (:token, :digest)")
_USE = text(
    "UPDATE core.opt_outs SET used_at = now() WHERE token_hash = :token AND used_at IS NULL"
    " AND created_at > now() - make_interval(hours => :hours) RETURNING digest"
)

router = APIRouter(prefix="/v1/opt-out")


async def _page(ctx: Current) -> None:
    if ctx.user_id != PAGE or ctx.account_id is not None or ctx.staff is not None:
        raise ApiError(403, "forbidden", "Use the opt-out page.")


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    email: Annotated[str, Field(max_length=320)]


class AskOut(BaseModel):
    """The web app puts the token in the link. It never gives it to the browser."""

    token: str


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    token: Annotated[str, Field(min_length=1, max_length=100)]


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@router.post("", status_code=201, dependencies=[Depends(_page)])
async def ask(body: AskIn, request: Request, cipher: Cipher) -> AskOut:
    keys = hash_keys(cipher, [Key(kind=Kind.email, value=body.email)], GLOBAL_KINDS)
    if not keys.good:
        fault = {"email": "Write one email address."}
        raise ApiError(422, "invalid_request", "The request is not valid.", fault)
    token = secrets.token_urlsafe(32)
    database: Database = request.app.state.database
    async with database.session(_ACTOR) as session:
        await session.execute(_CLEAN)
        await session.execute(_ADD, {"token": _hash(token), "digest": keys.good[0].digest})
    return AskOut(token=token)


@router.post("/confirm", status_code=204, dependencies=[Depends(_page)])
async def confirm(body: ConfirmIn, request: Request) -> Response:
    """The token and the entry are one transaction. After a fault, the link works again."""
    database: Database = request.app.state.database
    async with database.session(_ACTOR) as session:
        digest = await session.scalar(_USE, {"token": _hash(body.token), "hours": HOURS})
        if digest is None:
            raise ApiError(410, "link_ended", "This link ended, or somebody used it before.")
        await suppression.suppress(
            session, _ACTOR, [Hashed(Kind.email, digest)], Source.opt_out, _REASON
        )
    return Response(status_code=204)
