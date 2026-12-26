"""Razorpay: orders for packs, subscriptions for plans, and signed events.

The forms are from razorpay.com/docs. An amount is in paisa.
"""

import hashlib
import hmac
from collections.abc import Mapping

import httpx2

from prooflead.errors import ApiError
from prooflead.payments.models import (
    Ended,
    Event,
    Fact,
    Item,
    Paid,
    Period,
    Reversed,
    bad_signature,
)
from prooflead.payments.provider import Opened, Order, Store, call, reference

URL = "https://api.razorpay.com/v1"

# Razorpay permits a subscription of not more than 10 years.
_CYCLES = {Period.month: 120, Period.year: 10}
_NAMES = {Period.month: "monthly", Period.year: "yearly"}
_DISPUTE = {
    "payment.dispute.created": True,
    "payment.dispute.under_review": True,
    "payment.dispute.action_required": True,
    "payment.dispute.lost": True,
    "payment.dispute.won": False,
}
# In the other phases, the bank asks a question and takes no money.
_PHASES = ("chargeback", "pre_arbitration", "arbitration")
_ENDED = ("cancelled", "completed", "expired")


def check_signature(body: bytes, header: str, secret: str) -> None:
    wanted = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(wanted.encode(), header.encode()):
        raise bad_signature()


def _paid(payment: Item, item: Item | None) -> Fact | None:
    if payment.text("status") != "captured":
        return None
    ref = payment.text("id")
    return Paid(
        payment_ref=ref,
        charge_ref=ref,
        order_ref=payment.text("order_id") if item is None else None,
        subscription_ref=item.text("id") if item else None,
        order_id=(item or payment).order_id("notes"),
        amount=payment.number("amount"),
        currency=payment.text("currency"),
        paid_at=payment.time("created_at"),
        start=item.time("current_start") if item else None,
        end=item.time("current_end") if item else None,
    )


def _reversed(item: Item, active: bool) -> Fact:
    return Reversed(
        ref=item.text("id"),
        charge_ref=item.text("payment_id"),
        amount=item.number("amount"),
        currency=item.text("currency"),
        active=active,
    )


def _fact(kind: str, event: Item) -> Fact | None:
    def item(name: str) -> Item:
        return event.item("payload").item(name).item("entity")

    match kind:
        case "order.paid":
            return _paid(item("payment"), None)
        case "subscription.charged":
            return _paid(item("payment"), item("subscription"))
        case "refund.created" | "refund.processed":
            refund = item("refund")
            return _reversed(refund, True) if refund.text("status") == "processed" else None
        case "refund.failed":
            return _reversed(item("refund"), False)
        case "subscription.cancelled" | "subscription.completed":
            subscription = item("subscription")
            return Ended(
                subscription_ref=subscription.text("id"),
                at=event.time("created_at"),
                order_id=subscription.order_id("notes"),
            )
    if kind in _DISPUTE:
        dispute = item("dispute")
        if dispute.text("phase") in _PHASES:
            return _reversed(dispute, _DISPUTE[kind])
    return None


def read(body: bytes, headers: Mapping[str, str], secret: str) -> Event:
    check_signature(body, headers.get("x-razorpay-signature", ""), secret)
    event = Item.parse(body)
    kind = event.text("event")
    # The signature does not cover the ID. So each payment also counts one time by its own ID.
    event_id = headers.get("x-razorpay-event-id") or hashlib.sha256(body).hexdigest()
    if len(event_id) > 200 or not event_id.isascii() or not event_id.isprintable():
        raise ApiError(400, "bad_event", "The event has a different form.")
    return Event(event_id, kind, _fact(kind, event))


class Razorpay:
    def __init__(
        self, http: httpx2.AsyncClient, key_id: str, key_secret: str, webhook_secret: str
    ) -> None:
        self._http = http
        self.key_id = key_id
        self._auth = (key_id, key_secret)
        self._webhook_secret = webhook_secret

    def read(self, body: bytes, headers: Mapping[str, str]) -> Event:
        return read(body, headers, self._webhook_secret)

    async def _post(self, path: str, data: dict[str, object]) -> dict[str, object]:
        return await call(self._http, "POST", f"{URL}/{path}", json=data, auth=self._auth)

    async def open(self, order: Order, plan: Store) -> Opened:
        if order.period:
            return await self._subscribe(order, order.period, plan)
        receipt = order.id.replace("-", "")
        data: dict[str, object] = {
            "amount": order.amount,
            "currency": order.currency,
            "receipt": receipt,
            "notes": {"order": order.id},
        }
        try:
            return Opened(reference(await self._post("orders", data)))
        except ApiError:
            # Razorpay refuses a second order with the same receipt. Then the first one is there.
            found = await call(
                self._http, "GET", f"{URL}/orders", params={"receipt": receipt}, auth=self._auth
            )
            items = found.get("items")
            if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
                raise
            return Opened(reference(items[0]))

    async def _subscribe(self, order: Order, period: Period, plan: Store) -> Opened:
        plan_ref = await plan.get()
        if plan_ref is None:
            item = {"name": order.item_name, "amount": order.amount, "currency": order.currency}
            data: dict[str, object] = {"period": _NAMES[period], "interval": 1, "item": item}
            plan_ref = await plan.put(reference(await self._post("plans", data)))
        data = {
            "plan_id": plan_ref,
            "total_count": _CYCLES[period],
            "quantity": 1,
            "expire_by": int(order.expires_at.timestamp()),
            "notes": {"order": order.id},
        }
        ref = reference(await self._post("subscriptions", data))
        return Opened(ref, subscription_ref=ref)

    async def stop(self, subscription: str) -> None:
        """Ends the renewals now. The paid period does not change, because we keep it."""
        url = f"{URL}/subscriptions/{subscription}"
        try:
            data = {"cancel_at_cycle_end": False}
            await call(self._http, "POST", f"{url}/cancel", json=data, auth=self._auth)
        except ApiError:
            found = await call(self._http, "GET", url, auth=self._auth)
            if found.get("status") not in _ENDED:
                raise
