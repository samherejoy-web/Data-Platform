"""The public brand, and the brand page of the superadmin."""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_staff
from prooflead.brand import service
from prooflead.brand.images import CONTENT_TYPES, MAX_BYTES
from prooflead.brand.models import (
    ASSET_KEY,
    AssetOut,
    BrandOut,
    BrandOverview,
    DraftPublish,
    DraftSave,
    PublicBrand,
)
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError
from prooflead.storage import Storage

# A public request has no user, so the database shows it only the public rows.
_VISITOR = AccessContext(user_id="", account_id=None, role=None, staff=None, mfa=False)
_ASSET_HEADERS = {
    "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'",
    "x-content-type-options": "nosniff",
}

public_router = APIRouter(prefix="/v1/brand/public")
admin_router = APIRouter(prefix="/v1/admin/brand")

Superadmin = Annotated[AccessContext, Depends(require_staff(StaffRole.superadmin))]


async def _public_session(request: Request) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.database
    async with database.session(_VISITOR) as session:
        yield session


async def _staff_session(request: Request, ctx: Superadmin) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        yield session


# "function" scope commits before the response goes out.
PublicSession = Annotated[AsyncSession, Depends(_public_session, scope="function")]
StaffSession = Annotated[AsyncSession, Depends(_staff_session, scope="function")]


def _no_asset() -> ApiError:
    return ApiError(404, "not_found", "This file does not exist.")


async def _asset_response(request: Request, key: str, cache_control: str) -> Response:
    storage: Storage = request.app.state.storage
    data = await storage.get(key)
    if data is None:
        raise _no_asset()
    return Response(
        data,
        media_type=CONTENT_TYPES[key.rpartition(".")[2]],
        headers=_ASSET_HEADERS | {"cache-control": cache_control},
    )


@public_router.get("")
async def public_brand(session: PublicSession) -> PublicBrand:
    return PublicBrand.model_validate(await service.published_brand(session))


@public_router.get("/assets/{key}")
async def public_asset(key: str, request: Request) -> Response:
    if not ASSET_KEY.fullmatch(key):
        raise _no_asset()
    database: Database = request.app.state.database
    # The session ends before the read from storage, so a slow read keeps no connection.
    async with database.session(_VISITOR) as session:
        public = await service.is_public_asset(session, key)
    if not public:
        raise _no_asset()
    # The key is the hash of the content, so the file never changes.
    return await _asset_response(request, key, "public, max-age=31536000, immutable")


@admin_router.get("")
async def brand_overview(session: StaffSession) -> BrandOverview:
    return await service.overview(session)


@admin_router.put("/draft")
async def save_draft(
    body: DraftSave, request: Request, ctx: Superadmin, session: StaffSession
) -> BrandOut:
    storage: Storage = request.app.state.storage
    return BrandOut.model_validate(await service.save_draft(session, storage, ctx, body))


async def _read_upload(request: Request) -> bytes:
    # The length header can be false, so count the bytes.
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            message = f"A file can have at most {MAX_BYTES // 1024} KB."
            raise ApiError(413, "file_too_large", message)
    return bytes(data)


@admin_router.post("/assets", status_code=201)
async def upload_asset(request: Request, ctx: Superadmin) -> AssetOut:
    """The body is the file itself. Its bytes give the type, not its headers."""
    state = request.app.state
    data = await _read_upload(request)
    key, image = await service.add_asset(state.database, state.storage, ctx, data)
    return AssetOut(key=key, content_type=image.content_type)


@admin_router.get("/assets/{key}")
async def preview_asset(key: str, request: Request, ctx: Superadmin) -> Response:
    if not ASSET_KEY.fullmatch(key):
        raise _no_asset()
    return await _asset_response(request, key, "private, no-store")


@admin_router.post("/publish")
async def publish(body: DraftPublish, ctx: Superadmin, session: StaffSession) -> BrandOut:
    return BrandOut.model_validate(await service.publish(session, ctx, body.version))


@admin_router.post("/{brand_id}/restore")
async def restore(brand_id: uuid.UUID, ctx: Superadmin, session: StaffSession) -> BrandOut:
    return BrandOut.model_validate(await service.restore(session, ctx, brand_id))
