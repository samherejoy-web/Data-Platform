"""Price and reveal. The role billing sees no contact values."""

from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database, Role
from prooflead.delivery import reveal as service
from prooflead.delivery.models import PriceIn, PriceOut, RevealIn, RevealOut
from prooflead.errors import ApiError

router = APIRouter(prefix="/v1")

_need_member = require_account(Role.owner, Role.admin, Role.member)
Member = Annotated[AccessContext, Depends(_need_member)]


async def _session(request: Request, ctx: Member) -> AsyncIterator[AsyncSession]:
    """Only the rights of the account, also for staff who are members of it."""
    database: Database = request.app.state.database
    async with database.session(replace(ctx, staff=None)) as session:
        yield session


def _cipher(request: Request, ctx: Member) -> ContactCipher:
    cipher: ContactCipher | None = request.app.state.cipher
    if cipher is None:
        raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
    return cipher


# "function" scope commits before the response goes out.
Session = Annotated[AsyncSession, Depends(_session, scope="function")]
Cipher = Annotated[ContactCipher, Depends(_cipher)]


@router.post("/price")
async def read_price(body: PriceIn, ctx: Member, cipher: Cipher, session: Session) -> PriceOut:
    return await service.price(session, cipher, str(ctx.account_id), body)


@router.post("/reveal")
async def reveal(body: RevealIn, ctx: Member, cipher: Cipher, session: Session) -> RevealOut:
    return await service.reveal(session, cipher, ctx, body)
