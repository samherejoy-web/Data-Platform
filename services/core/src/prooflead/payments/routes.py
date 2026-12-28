"""Checkout, payments and the webhooks of the providers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, session_for
from prooflead.db import AccessContext, Role
from prooflead.errors import ApiError
from prooflead.payments import service
from prooflead.payments.models import (
    CheckoutIn,
    CheckoutOut,
    CountryIn,
    PaymentsOut,
    ProviderName,
)

# The web app has the same limit.
MAX_EVENT_BYTES = 1024 * 1024

router = APIRouter(prefix="/v1")

_need_payer = require_account(Role.owner, Role.billing)
Payer = Annotated[AccessContext, Depends(_need_payer)]
_need_reader = require_account(Role.owner, Role.admin, Role.billing)
Reader = Annotated[AccessContext, Depends(_need_reader)]
ReaderSession = Annotated[AsyncSession, session_for(_need_reader)]


@router.post("/payments/checkout")
async def checkout(body: CheckoutIn, ctx: Payer, request: Request) -> CheckoutOut:
    # No session here: a transaction must not wait for the provider.
    state = request.app.state
    return await service.checkout(state.database, state.providers, ctx, body)


@router.get("/payments")
async def read_payments(ctx: Reader, session: ReaderSession) -> PaymentsOut:
    return await service.overview(session, str(ctx.account_id))


@router.put("/billing-country")
async def set_country(body: CountryIn, ctx: Payer, request: Request) -> PaymentsOut:
    return await service.set_country(request.app.state.database, ctx, body.country)


@router.post("/payments/cancel")
async def cancel(ctx: Payer, request: Request) -> PaymentsOut:
    return await service.cancel(request.app.state.database, ctx)


async def _raw_body(request: Request) -> bytes:
    """The bytes as they came, because the signature is for them."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_EVENT_BYTES:
            raise ApiError(413, "too_large", "The request is too large.")
    return bytes(body)


@router.post("/webhooks/{provider}")
async def webhook(provider: ProviderName, request: Request) -> dict[str, bool]:
    """The signature is the proof. An event that we do not use also gets 200."""
    state = request.app.state
    adapter = state.providers.get(provider)
    event = adapter.read(await _raw_body(request), request.headers)
    await service.receive(state.database, provider, event)
    return {"received": True}
