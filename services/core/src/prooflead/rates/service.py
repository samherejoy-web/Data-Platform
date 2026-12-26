"""Find the active version, calculate a price, and change the versions."""

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.rates.models import RateCard, RateVersion, VersionCreate, VersionOut

_RAISED_BY_TRIGGER = "P0001"  # The PostgreSQL code of RAISE EXCEPTION.


async def active(session: AsyncSession, at: datetime | None = None) -> RateVersion:
    """The version with the last start time that is not after `at`.

    Without `at`, the database gives the time. Of two equal start times, the newer version wins.
    """
    version = await session.scalar(
        select(RateVersion)
        .where(RateVersion.starts_at <= (func.now() if at is None else at))
        .order_by(RateVersion.starts_at.desc(), RateVersion.id.desc())
        .limit(1)
    )
    if version is None:
        raise LookupError("no rate version at this time")
    return version


def for_plan(card: RateCard, plan: str) -> RateCard:
    """The card with the prices of this plan."""
    override = card.plans.get(plan)
    return card.model_copy(update=override.model_dump(exclude_none=True)) if override else card


def quote(
    card: RateCard, plan: str, emails: int, mobiles: int, other_phones: int, companies: int
) -> int:
    """The price in credits. The company price rounds up."""
    card = for_plan(card, plan)
    return (
        emails * card.email_record
        + mobiles * card.mobile_phone
        + other_phones * card.other_phone
        - (-companies // card.companies_per_credit)
    )


def _audit_form(version: RateVersion) -> dict[str, object]:
    return VersionOut.model_validate(version).model_dump(mode="json", include={"starts_at", "card"})


async def create_version(
    session: AsyncSession, ctx: AccessContext, body: VersionCreate
) -> RateVersion:
    # now() is the same in the whole transaction, so "now" is not in the past.
    now = (await session.execute(select(func.now()))).scalar_one()
    if body.starts_at is not None and body.starts_at < now:
        raise ApiError(
            422,
            "invalid_request",
            "The request is not valid.",
            {"starts_at": "The start time is in the past."},
        )
    version = RateVersion(card=body.card.stored(), created_by=ctx.user_id, reason=body.reason)
    if body.starts_at is not None:
        version.starts_at = body.starts_at
    session.add(version)
    await session.flush()
    await record(
        session,
        ctx,
        "rate.create",
        f"rate_version:{version.id}",
        None,
        _audit_form(version),
        body.reason,
    )
    return version


def _already_started() -> ApiError:
    return ApiError(409, "already_started", "This rate version has started.")


async def delete_version(session: AsyncSession, ctx: AccessContext, version_id: int) -> None:
    """Deletes a version that has not started."""
    # One statement checks the start time and deletes.
    try:
        version = await session.scalar(
            delete(RateVersion)
            .where(RateVersion.id == version_id, RateVersion.starts_at > func.clock_timestamp())
            .returning(RateVersion)
        )
    except DBAPIError as error:
        # The version can start while the delete waits for the row. Then the trigger refuses.
        if getattr(error.orig, "sqlstate", None) != _RAISED_BY_TRIGGER:
            raise
        raise _already_started() from None
    if version is None:
        if await session.get(RateVersion, version_id) is None:
            raise ApiError(404, "not_found", "This rate version does not exist.")
        raise _already_started()
    await record(
        session, ctx, "rate.delete", f"rate_version:{version_id}", _audit_form(version), None
    )
    # The audit log can make us wait. This error also rolls back the delete.
    if version.starts_at <= (await session.execute(select(func.clock_timestamp()))).scalar_one():
        raise _already_started()
