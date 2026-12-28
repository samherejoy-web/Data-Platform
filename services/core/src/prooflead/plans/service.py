"""Find the plan of an account, compare plans, and change the versions and the accounts."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.plans.models import (
    FREE,
    AccountOut,
    AccountPatch,
    AccountStatus,
    Catalog,
    Plan,
    PlanVersion,
    PlanVersionCreate,
    PlanVersionOut,
)

_RAISED_BY_TRIGGER = "P0001"  # The PostgreSQL code of RAISE EXCEPTION.
# Two new versions must see each other, so that no plan gets lost.
_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('plan_versions'))")
_ACCOUNT_PLAN = text("SELECT plan FROM core.account_settings WHERE account_id = :account")
_STATUS = text("SELECT status FROM core.account_settings WHERE account_id = :account")
_ADD_ACCOUNT = text(
    "INSERT INTO core.account_settings (account_id) VALUES (:account) ON CONFLICT DO NOTHING"
)
_READ_ACCOUNT = text(
    "SELECT account_id, status, approved_at, plan, daily_export_limit"
    " FROM core.account_settings WHERE account_id = :account FOR UPDATE"
)
_LIST_ACCOUNTS = text(
    "SELECT w.id AS account_id, coalesce(s.status, 'pending') AS status, s.approved_at,"
    " coalesce(s.plan, :free) AS plan, s.daily_export_limit"
    " FROM unnest(CAST(:accounts AS text[])) WITH ORDINALITY AS w (id, position)"
    " LEFT JOIN core.account_settings s ON s.account_id = w.id ORDER BY w.position"
)
_WRITE_ACCOUNT = text(
    "UPDATE core.account_settings SET status = :status, plan = :plan,"
    " daily_export_limit = :daily_export_limit,"
    " approved_at = CASE WHEN :status = 'approved' THEN coalesce(approved_at, now())"
    "   WHEN :status = 'pending' THEN NULL ELSE approved_at END"
    " WHERE account_id = :account"
)


async def active_version(session: AsyncSession, at: datetime | None = None) -> PlanVersion:
    """The version with the last start time that is not after `at`. Without `at`: now."""
    version = await session.scalar(
        select(PlanVersion)
        .where(PlanVersion.starts_at <= (func.now() if at is None else at))
        .order_by(PlanVersion.starts_at.desc(), PlanVersion.id.desc())
        .limit(1)
    )
    if version is None:
        raise LookupError("no plan version at this time")
    return version


async def active_catalog(session: AsyncSession) -> Catalog:
    return Catalog.model_validate((await active_version(session)).catalog)


def _find(plans: Sequence[Plan], key: str | None) -> Plan:
    # An unknown plan gives the lowest rights.
    return next((plan for plan in plans if plan.key == key), plans[0])


async def active_plan(session: AsyncSession, account: str) -> Plan:
    """The plan of the account. An account without settings has the free plan."""
    key = await session.scalar(_ACCOUNT_PLAN, {"account": account})
    return _find((await active_catalog(session)).plans, key)


async def check_not_suspended(session: AsyncSession, account: str) -> None:
    if await session.scalar(_STATUS, {"account": account}) == AccountStatus.suspended:
        raise ApiError(403, "account_suspended", "This account is suspended.")


def plan_at_least(plans: Sequence[Plan], have: str, need: str | None) -> bool:
    """True if the plan `have` is `need` or a higher plan. No plan is as high as an unknown one."""
    if need is None:
        return True
    order = [plan.key for plan in plans]
    return need in order and order.index(_find(plans, have).key) >= order.index(need)


def _fault(field: str, message: str) -> ApiError:
    return ApiError(422, "invalid_request", "The request is not valid.", {field: message})


async def _check_keys(session: AsyncSession, catalog: Catalog, start: datetime) -> None:
    """A plan never goes away: accounts and fields use its key."""
    mine = {plan.key for plan in catalog.plans}
    for version in await session.scalars(select(PlanVersion)):
        other = {plan["key"] for plan in version.catalog["plans"]}
        if version.starts_at <= start and other - mine:
            raise _fault("catalog.plans", "A plan of an earlier version is missing.")
        if version.starts_at > start and mine - other:
            raise _fault("catalog.plans", "A planned version does not have all these plans.")


def _audit_form(version: PlanVersion) -> dict[str, object]:
    return PlanVersionOut.model_validate(version).model_dump(
        mode="json", include={"starts_at", "catalog"}
    )


async def create_version(
    session: AsyncSession, ctx: AccessContext, body: PlanVersionCreate
) -> PlanVersion:
    await session.execute(_LOCK)
    # The time after the lock. So a version that waited starts after the version before it.
    now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
    if body.starts_at is not None and body.starts_at < now:
        raise _fault("starts_at", "The start time is in the past.")
    await _check_keys(session, body.catalog, body.starts_at or now)
    version = PlanVersion(
        catalog=body.catalog.model_dump(),
        created_by=ctx.user_id,
        reason=body.reason,
        starts_at=body.starts_at or now,
    )
    session.add(version)
    await session.flush()
    await record(
        session,
        ctx,
        "plan.create",
        f"plan_version:{version.id}",
        None,
        _audit_form(version),
        body.reason,
    )
    return version


def _already_started() -> ApiError:
    return ApiError(409, "already_started", "This plan version has started.")


async def list_versions(
    session: AsyncSession, before: int | None, rows: int
) -> list[PlanVersionOut]:
    """The newest versions first."""
    query = select(PlanVersion).order_by(PlanVersion.id.desc()).limit(rows)
    if before is not None:
        query = query.where(PlanVersion.id < before)
    return [PlanVersionOut.model_validate(version) for version in await session.scalars(query)]


async def delete_version(session: AsyncSession, ctx: AccessContext, version_id: int) -> None:
    """Deletes a version that has not started."""
    await session.execute(_LOCK)
    try:
        version = await session.scalar(
            delete(PlanVersion)
            .where(PlanVersion.id == version_id, PlanVersion.starts_at > func.clock_timestamp())
            .returning(PlanVersion)
        )
    except DBAPIError as error:
        # The version can start while the delete runs. Then the trigger refuses.
        if getattr(error.orig, "sqlstate", None) != _RAISED_BY_TRIGGER:
            raise
        raise _already_started() from None
    if version is None:
        if await session.get(PlanVersion, version_id) is None:
            raise ApiError(404, "not_found", "This plan version does not exist.")
        raise _already_started()
    await record(
        session, ctx, "plan.delete", f"plan_version:{version_id}", _audit_form(version), None
    )
    # The audit log can make us wait. This error also rolls back the delete.
    if version.starts_at <= (await session.execute(select(func.clock_timestamp()))).scalar_one():
        raise _already_started()


async def list_accounts(session: AsyncSession, accounts: list[str]) -> list[AccountOut]:
    """The settings of these accounts. An account without settings has the first settings."""
    rows = await session.execute(_LIST_ACCOUNTS, {"accounts": accounts, "free": FREE})
    return [AccountOut.model_validate(row) for row in rows]


async def change_account(
    session: AsyncSession, ctx: AccessContext, account: str, body: AccountPatch
) -> AccountOut:
    """Changes the settings of an account. It makes the row if there is none."""
    changes = {
        name: value
        for name, value in body.model_dump(exclude_unset=True, exclude={"reason"}).items()
        if value is not None or name == "daily_export_limit"
    }
    if "plan" in changes:
        keys = [plan.key for plan in (await active_catalog(session)).plans]
        if changes["plan"] not in keys:
            raise _fault("plan", "This plan does not exist.")
    values = {"account": account}
    await session.execute(_ADD_ACCOUNT, values)
    before = AccountOut.model_validate((await session.execute(_READ_ACCOUNT, values)).one())
    wanted = before.model_dump(include={"status", "plan", "daily_export_limit"}) | changes
    if wanted.items() <= before.model_dump().items():
        return before
    await session.execute(_WRITE_ACCOUNT, wanted | values)
    after = AccountOut.model_validate((await session.execute(_READ_ACCOUNT, values)).one())
    await record(
        session,
        ctx,
        "account.update",
        f"account:{account}",
        before.model_dump(mode="json"),
        after.model_dump(mode="json"),
        body.reason,
    )
    return after
