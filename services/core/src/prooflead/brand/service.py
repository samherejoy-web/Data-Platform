"""Brand versions: one draft, one published brand, and the old ones.

Each change takes one lock first, so changes run one after the other.
A version number is never used again. So an old page cannot change a newer draft.
"""

import asyncio
import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead import audit
from prooflead.brand.images import CleanImage, clean_logo, contrast
from prooflead.brand.models import Brand, BrandOut, BrandOverview, BrandValues, DraftSave
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.storage import Storage

MIN_CONTRAST = 4.5
_ASSET_FIELDS = ("logo_dark_key", "logo_light_key", "favicon_key")
_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('brand_versions'))")
_SET_ASSET = text("SELECT set_config('app.brand_asset', :key, true)")
# One thread: a large image needs much memory, so only one is open at a time.
_image_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="brand-image")


def _conflict() -> ApiError:
    return ApiError(409, "version_conflict", "The draft changed. Load it again.")


async def _with_status(session: AsyncSession, status: str) -> Brand | None:
    brand: Brand | None = await session.scalar(select(Brand).where(Brand.status == status))
    return brand


async def _next_version(session: AsyncSession) -> int:
    return (await session.scalar(select(func.max(Brand.version))) or 0) + 1


def _values(brand: Brand | None) -> dict[str, object] | None:
    return None if brand is None else BrandValues.model_validate(brand).model_dump()


async def published_brand(session: AsyncSession) -> Brand:
    return (await session.scalars(select(Brand).where(Brand.status == "published"))).one()


async def overview(session: AsyncSession) -> BrandOverview:
    brands = await session.scalars(select(Brand).order_by(Brand.published_at.desc()))
    items = [BrandOut.model_validate(brand) for brand in brands]
    return BrandOverview(
        published=next(item for item in items if item.status == "published"),
        draft=next((item for item in items if item.status == "draft"), None),
        archived=[item for item in items if item.status == "archived"],
    )


async def _check_new_assets(
    database: Database, storage: Storage, ctx: AccessContext, body: DraftSave
) -> None:
    """Each file must be in storage. A file that a brand uses already needs no check."""
    known: set[str | None] = {None}
    async with database.session(ctx) as session:
        columns = [getattr(Brand, name) for name in _ASSET_FIELDS]
        for keys in await session.execute(select(*columns)):
            known.update(keys)
    # The session has ended. Storage can be slow, so the check keeps no database connection.
    message = "Upload this file first."
    missing = {
        name: message
        for name in _ASSET_FIELDS
        if (key := getattr(body, name)) not in known and not await storage.exists(key)
    }
    if missing:
        raise ApiError(422, "unknown_asset", message, missing)


async def save_draft(
    database: Database, storage: Storage, ctx: AccessContext, body: DraftSave
) -> BrandOut:
    if contrast(body.accent, body.accent_ink) < MIN_CONTRAST:
        message = "The text on the accent colour is hard to read. Use a stronger contrast."
        raise ApiError(422, "low_contrast", message, {"accent": message, "accent_ink": message})
    await _check_new_assets(database, storage, ctx, body)
    async with database.session(ctx) as session:
        return BrandOut.model_validate(await _write_draft(session, ctx, body))


async def _write_draft(session: AsyncSession, ctx: AccessContext, body: DraftSave) -> Brand:
    await session.execute(_LOCK)
    draft = await _with_status(session, "draft")
    if body.version != (draft.version if draft else None):
        raise _conflict()
    before = _values(draft)
    version = await _next_version(session)
    if draft is None:
        draft = Brand(status="draft")
        session.add(draft)
    for name, value in body.model_dump(exclude={"version"}).items():
        setattr(draft, name, value)
    draft.version = version
    await session.flush()
    await audit.record(session, ctx, "brand.draft.save", str(draft.id), before, _values(draft))
    return draft


async def _replace_published(
    session: AsyncSession, ctx: AccessContext, brand: Brand, action: str
) -> Brand:
    old = await published_brand(session)
    old.status = "archived"
    await session.flush()  # The database allows one published brand, so this goes first.
    brand.status = "published"
    brand.published_at = func.clock_timestamp()
    session.add(brand)
    await session.flush()
    await session.refresh(brand)
    await audit.record(session, ctx, action, str(brand.id), _values(old), _values(brand))
    return brand


async def publish(session: AsyncSession, ctx: AccessContext, version: int) -> Brand:
    await session.execute(_LOCK)
    draft = await _with_status(session, "draft")
    if draft is None or draft.version != version:
        raise _conflict()
    return await _replace_published(session, ctx, draft, "brand.publish")


async def restore(session: AsyncSession, ctx: AccessContext, brand_id: uuid.UUID) -> Brand:
    await session.execute(_LOCK)
    old = await session.get(Brand, brand_id)
    if old is None or old.status != "archived":
        raise ApiError(404, "not_found", "This old brand does not exist.")
    copy = Brand(**_values(old) or {}, version=await _next_version(session))
    return await _replace_published(session, ctx, copy, "brand.restore")


async def add_asset(
    database: Database, storage: Storage, ctx: AccessContext, data: bytes
) -> tuple[str, CleanImage]:
    loop = asyncio.get_running_loop()
    image = await loop.run_in_executor(_image_thread, clean_logo, data)
    key = f"{hashlib.sha256(image.data).hexdigest()}.{image.extension}"
    # The file goes first. If the audit fails, no brand uses the file, so nobody sees it.
    await storage.put(key, image.data)
    async with database.session(ctx) as session:
        after = {"content_type": image.content_type, "bytes": len(image.data)}
        await audit.record(session, ctx, "brand.asset.upload", key, None, after)
    return key, image


async def is_public_asset(session: AsyncSession, key: str) -> bool:
    """True if a published or archived brand uses the file."""
    # The row security shows an archived brand only to a session that names one of its files.
    await session.execute(_SET_ASSET, {"key": key})
    found = await session.scalar(
        select(Brand.id)
        .where(
            Brand.status != "draft",
            or_(Brand.logo_dark_key == key, Brand.logo_light_key == key, Brand.favicon_key == key),
        )
        .limit(1)
    )
    return found is not None
