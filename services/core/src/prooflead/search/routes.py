"""The search routes. Each member of an account can use them."""

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, session_for
from prooflead.db import AccessContext
from prooflead.delivery.service import allowed_fields, find_field
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.search.client import SearchDown, SearchRefused
from prooflead.search.filters import Group, rules
from prooflead.search.sentence import Parsed, SentenceBody, ask_model, parse
from prooflead.search.service import (
    CountsBody,
    Search,
    SearchBody,
    SearchField,
    SearchResult,
    SearchRow,
    TotalBody,
    ValueCount,
    field_out,
    usable_fields,
)

log = logging.getLogger("prooflead.search")

# The web app waits 8 seconds. One search can have some calls, and this is the limit for all.
SEARCH_SECONDS = 7

# The last searches of this process, for the overview of the staff: the time, the milliseconds, and
# if it worked. It has no filter and no account.
RECENT: deque[tuple[float, int, bool]] = deque(maxlen=1000)

router = APIRouter(prefix="/v1/search/{entity}")

_need_account = require_account()
Context = Annotated[AccessContext, Depends(_need_account)]
Session = Annotated[AsyncSession, session_for(_need_account)]


def _unavailable() -> ApiError:
    return ApiError(503, "search_unavailable", "The search does not answer. Try again.")


async def open_search(entity: Entity, request: Request, ctx: Context) -> Search:
    state = request.app.state
    if state.search is None or state.cipher is None:
        raise _unavailable()
    # The session ends here. A request that waits for OpenSearch must not keep a connection.
    async with state.database.session(ctx) as session:
        fields = await usable_fields(session, entity)
    return Search(state.database, state.search, state.snapshots, state.cipher, ctx, entity, fields)


Found = Annotated[Search, Depends(open_search)]


@asynccontextmanager
async def measured(kind: str, filters: Group) -> AsyncIterator[dict[str, int]]:
    """Logs the time and the numbers. The filters can hold names, so they are not in the log."""
    start = time.monotonic()
    result: dict[str, int] = {}
    try:
        async with asyncio.timeout(SEARCH_SECONDS):
            yield result
    except (SearchDown, SearchRefused, TimeoutError) as error:
        RECENT.append((time.time(), round((time.monotonic() - start) * 1000), False))
        log.error("search failed", extra={"kind": kind, "error": str(error) or "timeout"})
        raise _unavailable() from None
    milliseconds = round((time.monotonic() - start) * 1000)
    RECENT.append((time.time(), milliseconds, True))
    log.info(
        "search",
        extra={
            "kind": kind,
            "milliseconds": milliseconds,
            "filters": sum(1 for _ in rules(filters)),
            **result,
        },
    )


@router.get("/fields")
async def list_fields(entity: Entity, session: Session, ctx: Context) -> list[SearchField]:
    allowed = await allowed_fields(session, str(ctx.account_id), entity)
    return [
        field_out(field, find_field(allowed, field.key))
        for field in await usable_fields(session, entity)
    ]


@router.post("/sentence")
async def read_sentence(
    entity: Entity, body: SentenceBody, request: Request, ctx: Context
) -> Parsed:
    """The filters of a sentence. It does not search, so that the customer can change them first."""
    state = request.app.state
    # The model can need some seconds, so no transaction stays open for it.
    async with state.database.session(ctx) as session:
        fields = await usable_fields(session, entity)
    found = None
    if state.model_http is not None:
        found = await ask_model(state.model_http, state.model, body.sentence, fields)
    return found or parse(body.sentence, fields, entity)


@router.post("")
async def find(body: SearchBody, search: Found) -> SearchResult:
    async with measured("rows", body.filters) as size:
        result = await search.rows(body)
        size["found"] = result.total
    return result


@router.get("/records/{record}")
async def read_record(record: uuid.UUID, search: Found) -> SearchRow:
    """One record with all columns. The contact values have a mask."""
    rows = await search.read([record], search.columns)
    if not rows:
        raise ApiError(404, "not_found", "There is no record with this ID.")
    return rows[0]


@router.post("/total")
async def total(body: TotalBody, search: Found) -> dict[str, int]:
    async with measured("total", body.filters) as size:
        size["found"] = await search.total(body)
    return {"total": size["found"]}


@router.post("/counts")
async def counts(body: CountsBody, search: Found) -> dict[str, list[ValueCount]]:
    async with measured("counts", body.filters) as size:
        result = await search.counts(body)
        size["found"] = len(result)
    return result
