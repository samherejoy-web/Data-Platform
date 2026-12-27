"""The export routes. Owner, admin and member export. Billing reads the list and the receipts."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response

from prooflead.auth import require_account
from prooflead.db import AccessContext, Role
from prooflead.errors import ApiError
from prooflead.exports.files import MEDIA
from prooflead.exports.models import (
    ExportIn,
    ExportOut,
    ExportPrice,
    ExportPriceIn,
    Format,
    ReceiptRow,
)
from prooflead.exports.service import Exports
from prooflead.search.client import SearchDown, SearchRefused
from prooflead.search.service import Search, usable_fields

router = APIRouter(prefix="/v1/exports")

# The web app waits 8 seconds. The transaction after the search needs a part of it.
SEARCH_SECONDS = 5

_need_member = require_account(Role.owner, Role.admin, Role.member)
_need_reader = require_account(Role.owner, Role.admin, Role.member, Role.billing)
Member = Annotated[AccessContext, Depends(_need_member)]
Reader = Annotated[AccessContext, Depends(_need_reader)]


def _exports(request: Request, ctx: AccessContext) -> Exports:
    state = request.app.state
    if state.cipher is None:
        raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
    # Only the rights of the account, also for staff who are members of it.
    return Exports(state.database, state.cipher, replace(ctx, staff=None))


def _of_member(request: Request, ctx: Member) -> Exports:
    return _exports(request, ctx)


def _of_reader(request: Request, ctx: Reader) -> Exports:
    return _exports(request, ctx)


def _select(request: Request, ctx: Member) -> Callable[[ExportPriceIn], Awaitable[list[uuid.UUID]]]:
    state = request.app.state
    unavailable = ApiError(503, "search_unavailable", "The search does not answer. Try again.")

    async def select(body: ExportPriceIn) -> list[uuid.UUID]:
        if state.search is None:
            raise unavailable
        async with state.database.session(replace(ctx, staff=None)) as session:
            fields = await usable_fields(session, body.entity)
        search = Search(
            state.database, state.search, state.snapshots, state.cipher, ctx, body.entity, fields
        )
        assert body.filters is not None and body.count is not None  # noqa: S101 - the model
        try:
            async with asyncio.timeout(SEARCH_SECONDS):
                return await search.ids(body.filters, body.sort, body.count)
        except (SearchDown, SearchRefused, TimeoutError):
            raise unavailable from None

    return select


Work = Annotated[Exports, Depends(_of_member)]
Read = Annotated[Exports, Depends(_of_reader)]
Select = Annotated[Callable[[ExportPriceIn], Awaitable[list[uuid.UUID]]], Depends(_select)]


@router.post("/price")
async def read_price(body: ExportPriceIn, exports: Work, select: Select) -> ExportPrice:
    return await exports.price(body, select)


@router.post("", status_code=201)
async def create(body: ExportIn, exports: Work, select: Select) -> ExportOut:
    return await exports.create(body, select)


@router.get("")
async def list_exports(
    exports: Read,
    before: uuid.UUID | None = None,
    rows: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[ExportOut]:
    return await exports.page(before, rows)


@router.get("/{one}")
async def read_one(one: uuid.UUID, exports: Read) -> ExportOut:
    return await exports.one(one)


@router.post("/{one}/cancel")
async def cancel(one: uuid.UUID, exports: Work) -> ExportOut:
    return await exports.cancel(one)


@router.get("/{one}/file")
async def read_file(one: uuid.UUID, exports: Work, request: Request) -> Response:
    row = await exports.file(one)
    data = await request.app.state.storage.get(row.file_key)
    if data is None:
        raise ApiError(410, "file_expired", "This file is not available.")
    name = f"export-{row.finished_at:%Y-%m-%d}-{str(row.id)[:8]}.{row.format}"
    return Response(
        data,
        media_type=MEDIA[Format(row.format)],
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{one}/receipt")
async def read_receipt(one: uuid.UUID, exports: Read) -> dict[str, Any]:
    return await exports.receipt(one)


@router.get("/{one}/receipt/rows")
async def read_receipt_rows(
    one: uuid.UUID,
    exports: Read,
    after: Annotated[int, Query(ge=0)] = 0,
    rows: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[ReceiptRow]:
    return await exports.receipt_rows(one, after, rows)
