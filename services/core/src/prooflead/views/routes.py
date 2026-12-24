"""Saved views. Every member of an account can read and change them."""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import current
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.views.models import SavedView, ViewCreate, ViewOut, ViewUpdate

VIEW_LIMIT = 200
# Makes the creates of one account wait for each other, so that the limit holds.
_LOCK_ACCOUNT = text("SELECT pg_advisory_xact_lock(hashtext('saved_views'), hashtext(:account_id))")

router = APIRouter(prefix="/v1/views")


def account_context(ctx: Annotated[AccessContext, Depends(current)]) -> AccessContext:
    if ctx.account_id is None:
        raise ApiError(403, "forbidden", "Select an account first.")
    return ctx


Context = Annotated[AccessContext, Depends(account_context)]


async def account_session(request: Request, ctx: Context) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        yield session


# "function" scope commits before the response goes out.
Session = Annotated[AsyncSession, Depends(account_session, scope="function")]


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "This view does not exist.")


@router.get("")
async def list_views(session: Session) -> list[ViewOut]:
    views = await session.scalars(select(SavedView).order_by(SavedView.name, SavedView.id))
    return [ViewOut.model_validate(view) for view in views]


@router.post("", status_code=201)
async def create_view(body: ViewCreate, ctx: Context, session: Session) -> ViewOut:
    await session.execute(_LOCK_ACCOUNT, {"account_id": ctx.account_id})
    count = await session.scalar(select(func.count(SavedView.id)))
    if (count or 0) >= VIEW_LIMIT:
        raise ApiError(422, "view_limit", f"An account can have {VIEW_LIMIT} views.")
    view = SavedView(account_id=ctx.account_id, owner_id=ctx.user_id, **body.model_dump())
    session.add(view)
    await session.flush()
    return ViewOut.model_validate(view)


@router.patch("/{view_id}")
async def update_view(view_id: uuid.UUID, body: ViewUpdate, session: Session) -> ViewOut:
    changes = body.model_dump(exclude={"version"}, exclude_none=True)
    # One statement checks the version and writes, so two saves cannot both win.
    view = await session.scalar(
        update(SavedView)
        .where(SavedView.id == view_id, SavedView.version == body.version)
        .values(version=SavedView.version + 1, **changes)
        .returning(SavedView)
    )
    if view is None:
        if await session.get(SavedView, view_id) is None:
            raise _not_found()
        raise ApiError(409, "version_conflict", "The view changed. Load it again.")
    return ViewOut.model_validate(view)


@router.delete("/{view_id}", status_code=204)
async def delete_view(view_id: uuid.UUID, session: Session) -> Response:
    deleted = await session.scalar(
        delete(SavedView).where(SavedView.id == view_id).returning(SavedView.id)
    )
    if deleted is None:
        raise _not_found()
    return Response(status_code=204)
