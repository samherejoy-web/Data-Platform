"""Orders, payments, and the credits and the plan that they give.

An event only stores a fact. `settle` then calculates what the account must have from all facts.
So the order and the number of the events do not matter.

The order of the locks is: the events, the account, then the audit log. No call to a provider runs
inside a transaction. A session of the customer can only read these tables, because an order gives
credits. The routes check the role, and then each write uses a worker session.
"""

import asyncio
import calendar
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.control import gates
from prooflead.credits import service as credits
from prooflead.credits.models import Source
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.jobs import WORKER
from prooflead.payments.lots import take_back
from prooflead.payments.models import (
    CheckoutIn,
    CheckoutOut,
    Ended,
    Event,
    Link,
    Paid,
    PaymentRow,
    PaymentsOut,
    Period,
    PlanRow,
    ProviderName,
    Reversed,
)
from prooflead.payments.provider import Opened, Order, unavailable
from prooflead.payments.providers import Providers
from prooflead.plans.models import FREE, Catalog, Price
from prooflead.plans.service import active_catalog, active_plan, active_version, plan_at_least
from prooflead.rates.models import RateCard
from prooflead.rates.service import active

log = logging.getLogger("prooflead.payments")

# The billing country gives the provider and the currency.
MARKETS = {"IN": (ProviderName.razorpay, "INR"), "US": (ProviderName.stripe, "USD")}
CHECKOUT_TIME = timedelta(hours=2)
# Stripe needs 30 minutes between the start and the end of a checkout.
LAST_START = timedelta(minutes=35)
# The web app waits 8 seconds for all of our work.
PROVIDER_SECONDS = 6
# A provider takes the money some time after the end of the period, also without a fault.
RENEWAL_TIME = timedelta(hours=6)
# The time until the next try, when a hold keeps credits that a refund must take.
RETRY_TIME = timedelta(hours=1)

_LOCK_EVENTS = text("SELECT pg_advisory_xact_lock(hashtext('payments'))")

_STATUS = text("SELECT status FROM core.account_settings WHERE account_id = :account")
_BILLING = text("SELECT * FROM core.billing_accounts WHERE account_id = :account")
_SAVE_COUNTRY = text(
    "INSERT INTO core.billing_accounts (account_id, country) VALUES (:account, :country)"
    " ON CONFLICT (account_id) DO UPDATE SET country = excluded.country"
)
_FIND_KEY = text("SELECT * FROM core.payment_orders WHERE account_id = :account AND key = :key")
_FIND_ORDER = text("SELECT * FROM core.payment_orders WHERE id = :id")
_RENEWS = text(
    "SELECT EXISTS (SELECT FROM core.payment_orders WHERE account_id = :account"
    " AND item = :item AND period = :period AND access_until > :now AND cancelled_at IS NULL)"
)
_ADD_ORDER = text(
    "INSERT INTO core.payment_orders (account_id, user_id, key, request_hash, provider, kind,"
    " item, item_name, period, amount, currency, credits, expiry_months, grace_days,"
    " plan_version_id, rate_version_id, return_path, created_at, expires_at)"
    " VALUES (:account, :user, :key, :hash, :provider, :kind, :item, :item_name, :period,"
    " :amount, :currency, :credits, :expiry_months, :grace_days, :plan_version, :rate_version,"
    " :return_path, :now, :expires_at) RETURNING *"
)
# The first answer stays. A second request with the same key gets the same checkout.
_SAVE_OPENED = text(
    "UPDATE core.payment_orders SET provider_ref = :ref, checkout_url = :url,"
    " subscription_ref = :subscription WHERE id = :id AND provider_ref IS NULL"
)
_SAVE_CUSTOMER = text(
    "UPDATE core.billing_accounts SET stripe_customer = coalesce(stripe_customer, :ref)"
    " WHERE account_id = :account RETURNING stripe_customer"
)
_FIND_PLAN = text(
    "SELECT ref FROM core.provider_plans WHERE provider = 'razorpay'"
    " AND provider_key = :provider_key AND name = :name AND period = :period"
    " AND amount = :amount AND currency = :currency"
)
_ADD_PLAN = text(
    "INSERT INTO core.provider_plans"
    " (provider, provider_key, name, period, amount, currency, ref)"
    " VALUES ('razorpay', :provider_key, :name, :period, :amount, :currency, :ref)"
    " ON CONFLICT DO NOTHING"
)

_OUTCOME = text(
    "SELECT outcome FROM core.payment_events WHERE provider = :provider AND event_id = :event"
)
_SAVE_EVENT = text(
    "INSERT INTO core.payment_events (provider, event_id, type, outcome)"
    " VALUES (:provider, :event, :type, :outcome)"
    " ON CONFLICT (provider, event_id) DO UPDATE"
    " SET outcome = excluded.outcome, received_at = excluded.received_at"
)
_ORDER_BY_REF = text(
    "SELECT * FROM core.payment_orders WHERE provider = :provider AND provider_ref = :ref"
)
_ORDER_BY_SUBSCRIPTION = text(
    "SELECT * FROM core.payment_orders WHERE provider = :provider AND subscription_ref = :ref"
)
_FIND_PAYMENT = text(
    "SELECT order_id FROM core.payments WHERE provider = :provider AND payment_ref = :ref"
)
_HAS_PAYMENT = text("SELECT EXISTS (SELECT FROM core.payments WHERE order_id = :order)")
_ADD_PAYMENT = text(
    "INSERT INTO core.payments (account_id, order_id, provider, payment_ref, charge_ref, amount,"
    " currency, paid_at, period_start, period_end) VALUES (:account, :order, :provider, :ref,"
    " :charge, :amount, :currency, :paid_at, :start, :end)"
)
_SAVE_CURRENCY = text(
    "UPDATE core.billing_accounts SET currency = :currency, country = :country"
    " WHERE account_id = :account AND currency IS NULL"
)
_SAVE_SUBSCRIPTION = text(
    "UPDATE core.payment_orders SET subscription_ref = :ref"
    " WHERE id = :id AND subscription_ref IS NULL"
)
_SAVE_END = text(
    "UPDATE core.payment_orders SET cancelled_at = least(cancelled_at, :at),"
    " stopped_at = coalesce(stopped_at, :now) WHERE id = :id"
)
_ADD_LINK = text(
    "INSERT INTO core.payment_links (provider, charge_ref, payment_ref)"
    " VALUES (:provider, :charge, :payment) ON CONFLICT DO NOTHING"
)
# A reversal that ended stays ended, because an older event can come later.
_SAVE_REVERSAL = text(
    "INSERT INTO core.payment_reversals AS r (provider, ref, charge_ref, amount, currency, active)"
    " VALUES (:provider, :ref, :charge, :amount, :currency, :active)"
    " ON CONFLICT (provider, ref) DO UPDATE SET active = r.active AND excluded.active,"
    " amount = excluded.amount, currency = excluded.currency"
)
_ACCOUNT_OF_CHARGE = text(
    "SELECT account_id FROM core.payments WHERE provider = :provider AND (charge_ref = :charge"
    " OR payment_ref = (SELECT payment_ref FROM core.payment_links"
    "   WHERE provider = :provider AND charge_ref = :charge))"
)

_ORDERS = text(
    "SELECT * FROM core.payment_orders WHERE account_id = :account AND kind = 'plan'"
    " AND EXISTS (SELECT FROM core.payments WHERE order_id = payment_orders.id)"
    " ORDER BY created_at, id"
)
# A refund and a dispute together are not more than the payment. If the currency is different,
# we cannot compare the amounts, so the full payment counts.
_PAYMENTS = text(
    "SELECT p.*, o.kind, o.period, o.credits, o.expiry_months,"
    " CAST(least(p.amount, coalesce((SELECT sum(CASE WHEN r.currency = p.currency THEN r.amount"
    "     ELSE p.amount END) FROM core.payment_reversals r"
    "   WHERE r.provider = p.provider AND r.active AND (r.charge_ref = p.charge_ref"
    "     OR r.charge_ref IN (SELECT l.charge_ref FROM core.payment_links l"
    "       WHERE l.provider = p.provider AND l.payment_ref = p.payment_ref))), 0)) AS bigint)"
    " AS returned"
    " FROM core.payments p JOIN core.payment_orders o ON o.id = p.order_id"
    " WHERE p.account_id = :account ORDER BY p.period_start, p.id"
)
_LOTS = text(
    "SELECT p.lot_id, p.payment_id, p.month, p.credits, l.remaining, l.ends_at"
    " FROM core.payment_lots p JOIN core.credit_lots l ON l.id = p.lot_id"
    " WHERE p.account_id = :account"
)
_ADD_LOT = text(
    "INSERT INTO core.payment_lots (lot_id, account_id, payment_id, month, credits)"
    " VALUES (:lot, :account, :payment, :month, :credits)"
)
_REMAINING = text("SELECT coalesce(sum(remaining), 0) FROM core.credit_lots WHERE id = ANY(:lots)")
_SAVE_PAYMENT = text(
    "UPDATE core.payments SET reversed = :returned, credits_taken = :taken WHERE id = :id"
)
_SAVE_ACCESS = text(
    "UPDATE core.payment_orders SET paid_until = :paid, access_until = :access,"
    " cancelled_at = :cancelled WHERE id = :id"
)
_SAVE_NEXT = text(
    "UPDATE core.billing_accounts SET settle_at = :next, plan = :plan WHERE account_id = :account"
)
_ADD_SETTINGS = text(
    "INSERT INTO core.account_settings (account_id) VALUES (:account) ON CONFLICT DO NOTHING"
)
_READ_PLAN = text("SELECT plan FROM core.account_settings WHERE account_id = :account FOR UPDATE")
_SAVE_PLAN = text("UPDATE core.account_settings SET plan = :plan WHERE account_id = :account")
_DUE = text(
    "SELECT account_id FROM core.billing_accounts WHERE settle_at <= :now AND account_id > :after"
    " ORDER BY account_id LIMIT :group"
)
_TO_STOP = text(
    "SELECT id, provider, subscription_ref FROM core.payment_orders"
    " WHERE cancelled_at IS NOT NULL AND stopped_at IS NULL AND subscription_ref IS NOT NULL"
    " ORDER BY cancelled_at"
)
_SAVE_STOP = text("UPDATE core.payment_orders SET stopped_at = now() WHERE id = :id")

_CANCEL = text(
    "UPDATE core.payment_orders SET cancelled_at = :now, access_until ="
    " CASE WHEN paid_until > :now THEN paid_until ELSE access_until END"
    " WHERE account_id = :account AND kind = 'plan' AND access_until > :now"
    " AND cancelled_at IS NULL RETURNING id"
)
_SETTLE_NOW = text("UPDATE core.billing_accounts SET settle_at = :now WHERE account_id = :account")
_LIVE = text(
    "SELECT * FROM core.payment_orders WHERE account_id = :account AND kind = 'plan'"
    " AND access_until > :now ORDER BY created_at DESC, id"
)
_LIST = text(
    "SELECT CAST(p.id AS text) AS id, o.kind, o.item, o.period, p.amount, p.currency, p.paid_at,"
    " CASE p.reversed WHEN 0 THEN 'paid' WHEN p.amount THEN 'returned'"
    "   ELSE 'partly_returned' END AS status"
    " FROM core.payments p JOIN core.payment_orders o ON o.id = p.order_id"
    " WHERE p.account_id = :account ORDER BY p.paid_at DESC, p.id LIMIT 200"
)


def add_months(start: datetime, months: int) -> datetime:
    """The same day of a later month, or the last day if the month is shorter."""
    start = start.astimezone(UTC)
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    day = min(start.day, calendar.monthrange(year, month + 1)[1])
    return start.replace(year=year, month=month + 1, day=day)


# Checkout


def _fault(field: str, message: str) -> ApiError:
    return ApiError(422, "invalid_request", "The request is not valid.", {field: message})


def _item(catalog: Catalog, body: CheckoutIn) -> tuple[str, str, Price, int]:
    """The key, the name, the price and the credits of the plan or the pack."""
    if body.pack is not None:
        for pack in catalog.packs:
            if pack.key == body.pack:
                return pack.key, pack.name, pack.price, pack.credits
        raise _fault("pack", "This pack does not exist.")
    for plan in catalog.plans:
        if plan.key == body.plan and plan.for_sale and plan.key != FREE:
            price = plan.year if body.period == Period.year else plan.month
            return plan.key, plan.name, price, plan.monthly_credits
    raise _fault("plan", "This plan is not for sale.")


async def _market(
    session: AsyncSession, account: str, wanted: str | None
) -> tuple[ProviderName, str]:
    billing = (await session.execute(_BILLING, {"account": account})).one_or_none()
    country = wanted or (billing.country if billing else None)
    if country is None:
        raise ApiError(422, "country_missing", "Select the billing country.")
    await _check_change(session, billing, country)
    if country not in MARKETS:
        raise ApiError(422, "country_not_supported", "We cannot take payments from this country.")
    provider, currency = MARKETS[country]
    if billing is None or billing.country != country:
        await session.execute(_SAVE_COUNTRY, {"account": account, "country": country})
    return provider, currency


async def _check_change(session: AsyncSession, billing: Row[Any] | None, country: str) -> None:
    """Refuses a change after a payment, and a change away from a refused country."""
    if billing is None or billing.country == country:
        return
    if billing.currency is not None:
        raise ApiError(409, "currency_fixed", "The currency of this account cannot change.")
    if billing.country in (await gates.active(session)).refused_buyers:
        raise gates.refused_buyer()


async def set_country(database: Database, ctx: AccessContext, country: str) -> PaymentsOut:
    """Stores the billing country. An account needs it before its first contact value."""
    account = str(ctx.account_id)
    async with database.session(WORKER) as session:
        await credits.lock_account(session, account)
        billing = (await session.execute(_BILLING, {"account": account})).one_or_none()
        await _check_change(session, billing, country)
        if billing is None or billing.country != country:
            await session.execute(_SAVE_COUNTRY, {"account": account, "country": country})
            before = {"country": billing.country} if billing else None
            await record(
                session, ctx, "billing.country", f"account:{account}", before, {"country": country}
            )
        return await overview(session, account)


async def _reserve(
    session: AsyncSession, providers: Providers, ctx: AccessContext, body: CheckoutIn
) -> Row[Any]:
    """The stored order of this request. A new order pins the versions of the price."""
    account = str(ctx.account_id)
    now = await credits.lock_account(session, account)
    if await session.scalar(_STATUS, {"account": account}) == "suspended":
        raise ApiError(403, "account_suspended", "This account is suspended.")
    digest = credits.request_hash(**body.model_dump(mode="json"))
    values: dict[str, Any] = {"account": account, "key": body.key}
    if old := (await session.execute(_FIND_KEY, values)).one_or_none():
        if old.request_hash != digest:
            raise credits.key_reused()
        limit = old.expires_at if old.provider_ref else old.expires_at - LAST_START
        if now >= limit:
            raise ApiError(409, "checkout_expired", "This checkout ended. Start a new one.")
        providers.get(ProviderName(old.provider))
        return old
    version, rate = await active_version(session), await active(session)
    item, name, price, item_credits = _item(Catalog.model_validate(version.catalog), body)
    values |= {"item": item, "period": body.period, "now": now}
    if body.plan and await session.scalar(_RENEWS, values):
        raise ApiError(409, "already_subscribed", "This plan is active, and it renews.")
    provider, currency = await _market(session, account, body.country)
    providers.get(provider)
    card = RateCard.model_validate(rate.card)
    if body.plan and (override := card.plans.get(body.plan)):
        card = card.model_copy(update=override.model_dump(exclude_none=True))
    values |= {
        "user": ctx.user_id,
        "hash": digest,
        "provider": provider,
        "kind": "plan" if body.plan else "pack",
        "item_name": name,
        "amount": price.inr if currency == "INR" else price.usd,
        "currency": currency,
        "credits": item_credits,
        "expiry_months": card.rollover_months if body.plan else card.pack_expiry_months,
        "grace_days": card.grace_days,
        "plan_version": version.id,
        "rate_version": rate.id,
        "return_path": body.return_path,
        "expires_at": now + CHECKOUT_TIME,
    }
    return (await session.execute(_ADD_ORDER, values)).one()


class _Customer:
    """The Stripe customer of the account."""

    def __init__(self, database: Database, account: str) -> None:
        self._database, self._account = database, account

    async def get(self) -> str | None:
        async with self._database.session(WORKER) as session:
            row = (await session.execute(_BILLING, {"account": self._account})).one()
            found: str | None = row.stripe_customer
            return found

    async def put(self, ref: str) -> str:
        async with self._database.session(WORKER) as session:
            values = {"account": self._account, "ref": ref}
            return str((await session.execute(_SAVE_CUSTOMER, values)).scalar_one())


class _Plan:
    """The Razorpay plan for a price. All accounts use it."""

    def __init__(self, database: Database, order: Row[Any], provider_key: str | None) -> None:
        self._database = database
        self._values = {
            "provider_key": provider_key,
            "name": order.item_name,
            "period": order.period,
            "amount": order.amount,
            "currency": order.currency,
        }

    async def get(self) -> str | None:
        async with self._database.session(WORKER) as session:
            found: str | None = await session.scalar(_FIND_PLAN, self._values)
            return found

    async def put(self, ref: str) -> str:
        async with self._database.session(WORKER) as session:
            await session.execute(_ADD_PLAN, self._values | {"ref": ref})
            return str((await session.execute(_FIND_PLAN, self._values)).scalar_one())


def _answer(order: Row[Any], providers: Providers) -> CheckoutOut:
    out = CheckoutOut(
        order=str(order.id), provider=order.provider, amount=order.amount, currency=order.currency
    )
    if out.provider == ProviderName.stripe:
        out.url = order.checkout_url
    else:
        out.key_id = providers.razorpay_key
        out.subscription_ref = order.subscription_ref
        out.order_ref = None if order.subscription_ref else order.provider_ref
    return out


async def _open(database: Database, providers: Providers, row: Row[Any]) -> Opened:
    async with database.session(WORKER) as session:
        billing = (await session.execute(_BILLING, {"account": row.account_id})).one()
    order = Order(
        id=str(row.id),
        billing_id=str(billing.id),
        item_name=row.item_name,
        period=Period(row.period) if row.period else None,
        amount=row.amount,
        currency=row.currency,
        created_at=row.created_at,
        expires_at=row.expires_at,
        return_path=row.return_path,
    )
    name = ProviderName(row.provider)
    store = (
        _Customer(database, row.account_id)
        if name == ProviderName.stripe
        else _Plan(database, row, providers.razorpay_key)
    )
    try:
        async with asyncio.timeout(PROVIDER_SECONDS):
            return await providers.get(name).open(order, store)
    except TimeoutError:
        raise unavailable() from None


async def checkout(
    database: Database, providers: Providers, ctx: AccessContext, body: CheckoutIn
) -> CheckoutOut:
    """Stores the order, asks the provider for a checkout, and stores its references."""
    async with database.session(WORKER) as session:
        order = await _reserve(session, providers, ctx, body)
    if order.provider_ref is None:
        opened = await _open(database, providers, order)
        values = {
            "id": order.id,
            "ref": opened.provider_ref,
            "url": opened.url,
            "subscription": opened.subscription_ref,
        }
        async with database.session(WORKER) as session:
            await session.execute(_SAVE_OPENED, values)
            order = (await session.execute(_FIND_ORDER, {"id": order.id})).one()
    return _answer(order, providers)


# Events


async def receive(database: Database, provider: ProviderName, event: Event) -> None:
    """Counts an event with a good signature. An error rolls it back, so that it comes again."""
    if event.fact is None:
        return
    values = {"provider": provider, "event": event.id, "type": event.type}
    async with database.session(WORKER) as session:
        # One event at a time. Else a payment and its refund would not see each other.
        await session.execute(_LOCK_EVENTS)
        if await session.scalar(_OUTCOME, values) == "done":
            return
        outcome = await _apply(session, provider, event.fact)
        await session.execute(_SAVE_EVENT, values | {"outcome": outcome})
    if outcome != "done":
        # A person must look at this payment at the provider. The log has no reference to it.
        log.error(
            "payment event not counted",
            extra={"provider": str(provider), "event": event.type, "outcome": outcome},
        )


async def _apply(
    session: AsyncSession, provider: ProviderName, fact: Paid | Link | Reversed | Ended
) -> str:
    if isinstance(fact, Paid):
        return await _pay(session, provider, fact)
    if isinstance(fact, Ended):
        order = await _order_of(session, provider, fact)
        if order is None:
            return "unmatched"
        if not await _save_subscription(session, order, fact):
            return "refused"
        now = await credits.lock_account(session, order.account_id)
        await session.execute(_SAVE_END, {"id": order.id, "at": fact.at, "now": now})
        await settle(session, order.account_id)
        return "done"
    values = {"provider": provider, "charge": fact.charge_ref}
    if isinstance(fact, Link):
        await session.execute(_ADD_LINK, values | {"payment": fact.payment_ref})
    else:
        change = {
            "ref": fact.ref,
            "amount": fact.amount,
            "currency": fact.currency,
            "active": fact.active,
        }
        await session.execute(_SAVE_REVERSAL, values | change)
    # Without a payment, the fact waits for it.
    if account := await session.scalar(_ACCOUNT_OF_CHARGE, values):
        await settle(session, account)
    return "done"


async def _order_of(
    session: AsyncSession, provider: ProviderName, fact: Paid | Ended
) -> Row[Any] | None:
    """Our order. The stored references find it, and the customer must agree with it.

    A Stripe subscription has a new ID, so only the metadata names the order the first time. Then
    the customer, which we stored before the checkout, proves the account.
    """
    order = None
    if isinstance(fact, Paid) and fact.order_ref is not None:
        values = {"provider": provider, "ref": fact.order_ref}
        order = (await session.execute(_ORDER_BY_REF, values)).one_or_none()
    elif fact.subscription_ref is not None:
        values = {"provider": provider, "ref": fact.subscription_ref}
        order = (await session.execute(_ORDER_BY_SUBSCRIPTION, values)).one_or_none()
        if order is None and provider == ProviderName.stripe and fact.order_id:
            try:
                named = {"id": uuid.UUID(fact.order_id)}
            except ValueError:
                return None
            order = (await session.execute(_FIND_ORDER, named)).one_or_none()
            if order is not None and (order.provider, order.kind) != (provider, "plan"):
                return None
    if order is None:
        return None
    agrees = fact.order_id in (None, str(order.id))
    if provider == ProviderName.stripe:
        billing = (await session.execute(_BILLING, {"account": order.account_id})).one()
        agrees = agrees and fact.customer == billing.stripe_customer is not None
    if not agrees:
        raise ApiError(400, "wrong_account", "The event names a different account.")
    return order


async def _save_subscription(session: AsyncSession, order: Row[Any], fact: Paid | Ended) -> bool:
    """Stores the ID of a new subscription. False if the order has a different one."""
    if fact.subscription_ref is None or order.subscription_ref == fact.subscription_ref:
        return True
    if order.subscription_ref is not None:
        return False
    named = {"id": order.id, "ref": fact.subscription_ref}
    await session.execute(_SAVE_SUBSCRIPTION, named)
    return True


async def _pay(session: AsyncSession, provider: ProviderName, fact: Paid) -> str:
    order = await _order_of(session, provider, fact)
    if order is None:
        return "unmatched"
    account = order.account_id
    await credits.lock_account(session, account)
    values = {"provider": provider, "ref": fact.payment_ref, "account": account}
    if known := await session.scalar(_FIND_PAYMENT, values):
        return "done" if known == order.id else "refused"
    billing = (await session.execute(_BILLING, values)).one()
    start = fact.start or fact.paid_at
    end = fact.end if order.kind == "plan" else None
    if (
        (fact.amount, fact.currency) != (order.amount, order.currency)
        or billing.currency not in (None, order.currency)
        or (order.kind == "plan" and (end is None or end <= start))
        or (order.kind == "pack" and await session.scalar(_HAS_PAYMENT, {"order": order.id}))
        or not await _save_subscription(session, order, fact)
    ):
        return "refused"
    country = next(name for name, market in MARKETS.items() if market[1] == order.currency)
    await session.execute(_SAVE_CURRENCY, values | {"currency": order.currency, "country": country})
    payment = {
        "order": order.id,
        "charge": fact.charge_ref,
        "amount": fact.amount,
        "currency": fact.currency,
        "paid_at": fact.paid_at,
        "start": start,
        "end": end,
    }
    await session.execute(_ADD_PAYMENT, values | payment)
    await settle(session, account)
    return "done"


# The credits and the plan


async def settle(session: AsyncSession, account: str) -> None:
    """Makes the credits and the plan agree with the payments. It can run at any time.

    The session must be a worker session.
    """
    now = await credits.lock_account(session, account)
    values = {"account": account}
    payments = (await session.execute(_PAYMENTS, values)).all()
    lots = (await session.execute(_LOTS, values)).all()
    times: list[datetime] = []
    for payment in payments:
        mine = [lot for lot in lots if lot.payment_id == payment.id]
        times += await _settle_payment(session, now, payment, mine)
    orders = (await session.execute(_ORDERS, values)).all()
    plans, ends = await _settle_plans(session, now, orders, payments)
    plan = await _set_plan(session, account, plans)
    next_time = min(times + ends, default=None)
    await session.execute(_SAVE_NEXT, values | {"next": next_time, "plan": plan})


async def _settle_payment(
    session: AsyncSession, now: datetime, payment: Row[Any], lots: Sequence[Row[Any]]
) -> list[datetime]:
    """Gives the credits that are due, and takes credits for returned money.

    It returns the time of the next work.
    """
    account = payment.account_id
    times: list[datetime] = []
    source = Source.plan if payment.kind == "plan" else Source.pack
    ids = [lot.lot_id for lot in lots]
    ends = [lot.ends_at for lot in lots]
    done = {lot.month for lot in lots}
    given = sum(lot.credits for lot in lots if lot.month is not None)

    async def give(amount: int, key: str, ends_at: datetime | None, month: int | None) -> None:
        lot = await credits.grant(session, account, amount, source, key, ends_at)
        values = {"lot": lot, "account": account, "payment": payment.id}
        await session.execute(_ADD_LOT, values | {"month": month, "credits": amount})
        ids.append(lot)
        ends.append(ends_at)

    # The month of a plan has its own time. Zero months for a pack means that it has no end.
    life = payment.expiry_months + (payment.kind == "plan")
    months = 12 if payment.period == Period.year else 1
    for month in range(months if payment.credits else 0):
        start = add_months(payment.period_start, month)
        if month in done:
            continue
        if month and (payment.returned == payment.amount or start >= payment.period_end):
            break
        if month and start > now:
            times.append(start)
            break
        ends_at = add_months(start, life) if life else None
        if ends_at is not None and ends_at <= now:
            continue
        await give(payment.credits, f"pay:{payment.id}:{month}", ends_at, month)
        given += payment.credits

    # The division rounds down, so the customer keeps the part of a credit.
    target = given * payment.returned // payment.amount
    taken = payment.credits_taken
    if target > taken:
        # Each call that takes credits changes `taken`. A call that takes nothing uses no key.
        key = f"return:{payment.id}:{taken}:{len(ids)}"
        taken += await take_back(session, account, ids, target - taken, source, key)
        if taken < target and await session.scalar(_REMAINING, {"lots": ids}):
            # An open hold needs these credits now.
            times.append(now + RETRY_TIME)
    elif target < taken:
        # We won a dispute, or a refund failed.
        known = [one for one in ends if one is not None]
        end = max([now + timedelta(days=credits.RETURN_DAYS), *known])
        ends_at = end if len(known) == len(ends) else None
        await give(taken - target, f"won:{payment.id}:{len(ids)}", ends_at, None)
        taken = target
    if (payment.returned, taken) != (payment.reversed, payment.credits_taken):
        values = {"id": payment.id, "returned": payment.returned, "taken": taken}
        await session.execute(_SAVE_PAYMENT, values)
    return times


def _access_end(
    order: Row[Any], paid: datetime, returned: bool, cancelled: datetime | None
) -> datetime:
    # A plan that was cancelled in the paid time has no grace.
    if returned or (cancelled is not None and cancelled < paid):
        return paid
    return paid + max(timedelta(days=order.grace_days), RENEWAL_TIME)


async def _settle_plans(
    session: AsyncSession, now: datetime, orders: Sequence[Row[Any]], payments: Sequence[Row[Any]]
) -> tuple[list[str], list[datetime]]:
    """The plans that the customer has now, and the times when they end."""
    states: list[tuple[Row[Any], datetime | None, bool, datetime | None]] = []
    renewing = None
    for order in orders:
        periods = [one for one in payments if one.order_id == order.id]
        paid = max((one.period_end for one in periods if one.returned < one.amount), default=None)
        # A customer who got the money of the last period back does not continue.
        returned = paid is None or paid < max(one.period_end for one in periods)
        cancelled = order.cancelled_at or (now if returned else None)
        states.append((order, paid, returned, cancelled))
        if paid and cancelled is None and _access_end(order, paid, returned, None) > now:
            renewing = order.id
    plans, ends = [], []
    for order, paid, returned, cancelled in states:
        # Only the newest plan renews. This also stops a plan whose grace ended.
        if cancelled is None and order.id != renewing:
            cancelled = now
        access = _access_end(order, paid, returned, cancelled) if paid else None
        if access is not None and access > now:
            plans.append(order.item)
            ends.append(access)
        if (paid, access, cancelled) != (order.paid_until, order.access_until, order.cancelled_at):
            values = {"id": order.id, "paid": paid, "access": access, "cancelled": cancelled}
            await session.execute(_SAVE_ACCESS, values)
    return plans, ends


def _highest(catalog: Catalog, plans: Sequence[str]) -> str:
    order = [plan.key for plan in catalog.plans]
    return max((plan for plan in plans if plan in order), key=order.index, default=FREE)


async def _set_plan(session: AsyncSession, account: str, plans: Sequence[str]) -> str:
    """Changes the plan of the account, but not to a lower plan than staff gave.

    If the account has a lower plan than the paid one, the paid plan comes back.
    """
    values = {"account": account}
    given = (await session.execute(_BILLING, values)).one().plan
    catalog = await active_catalog(session)
    wanted = _highest(catalog, plans)
    if wanted == given == FREE:
        return wanted
    await session.execute(_ADD_SETTINGS, values)
    have = str((await session.execute(_READ_PLAN, values)).scalar_one())
    # A higher plan than before the payment is from staff. An equal one is from the last payment.
    if have == wanted or (have != given and plan_at_least(catalog.plans, have, wanted)):
        return wanted
    await session.execute(_SAVE_PLAN, values | {"plan": wanted})
    target = f"account:{account}"
    await record(session, WORKER, "payment.plan", target, {"plan": have}, {"plan": wanted})
    return wanted


# The worker


async def run_due(database: Database, group: int = 500) -> int:
    """Settles the accounts whose time came. Each account has its own transaction."""
    after, count = "", 0
    while True:
        async with database.session(WORKER) as session:
            values = {"now": await credits.clock(session), "after": after, "group": group}
            accounts = (await session.scalars(_DUE, values)).all()
        for account in accounts:
            try:
                async with database.session(WORKER) as session:
                    await settle(session, account)
                count += 1
            except Exception as error:
                # One bad account must not stop the others.
                log.error("account not settled", extra={"error": type(error).__name__})
        if len(accounts) < group:
            return count
        after = accounts[-1]


async def stop_due(database: Database, providers: Providers) -> int:
    """Stops the renewals at the providers. After a fault, the next run tries again."""
    async with database.session(WORKER) as session:
        orders = (await session.execute(_TO_STOP)).all()
    stopped = 0
    for order in orders:
        try:
            await providers.get(ProviderName(order.provider)).stop(order.subscription_ref)
            async with database.session(WORKER) as session:
                await session.execute(_SAVE_STOP, {"id": order.id})
            stopped += 1
        except Exception as error:
            log.error("renewal not stopped", extra={"error": type(error).__name__})
    return stopped


# The customer


def _state(order: Row[Any], now: datetime) -> str:
    if order.paid_until <= now:
        return "past_due"
    return "ending" if order.cancelled_at else "active"


async def overview(session: AsyncSession, account: str) -> PaymentsOut:
    now = await credits.clock(session)
    values = {"account": account, "now": now}
    billing = (await session.execute(_BILLING, values)).one_or_none()
    plans = [
        PlanRow(
            plan=order.item,
            period=order.period,
            amount=order.amount,
            currency=order.currency,
            status=_state(order, now),
            renews=order.cancelled_at is None,
            paid_until=order.paid_until,
        )
        for order in await session.execute(_LIVE, values)
    ]
    catalog = await active_catalog(session)
    paid = _highest(catalog, [plan.plan for plan in plans])
    return PaymentsOut(
        country=billing.country if billing else None,
        currency=billing.currency if billing else None,
        plan=paid,
        current_plan=_highest(catalog, [paid, (await active_plan(session, account)).key]),
        plans=plans,
        payments=[PaymentRow.model_validate(row) for row in await session.execute(_LIST, values)],
    )


async def cancel(database: Database, ctx: AccessContext) -> PaymentsOut:
    """Stops the renewal. The customer keeps the paid period. The worker tells the provider."""
    account = str(ctx.account_id)
    async with database.session(WORKER) as session:
        values = {"account": account, "now": await credits.lock_account(session, account)}
        changed = (await session.execute(_CANCEL, values)).all()
        found = await overview(session, account)
        if not found.plans:
            raise ApiError(404, "not_found", "There is no active plan.")
        if changed:
            await session.execute(_SETTLE_NOW, values)
            before, after = {"renews": True}, {"renews": False}
            await record(session, ctx, "payment.cancel", f"account:{account}", before, after)
        return found
