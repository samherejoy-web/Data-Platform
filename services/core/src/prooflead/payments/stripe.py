"""Stripe: Checkout Sessions, subscriptions and signed events.

The forms are from docs.stripe.com, version 2026-12-16.endive. The webhook endpoint at Stripe must
use the same version, because the version of the endpoint decides the form of the events.
"""

import hashlib
import hmac
import time
from collections.abc import Mapping

import httpx2

from prooflead.errors import ApiError
from prooflead.payments.models import (
    Ended,
    Event,
    Fact,
    Item,
    Link,
    Paid,
    Reversed,
    bad_signature,
)
from prooflead.payments.provider import Opened, Order, Store, call, reference, unavailable

URL = "https://api.stripe.com/v1"
VERSION = "2026-12-16.endive"
TOLERANCE_SECONDS = 300

# The money goes away only with these states. The states that start with "warning" are questions.
_DISPUTE = {
    "needs_response": True,
    "under_review": True,
    "appeal_needs_response": True,
    "appeal_under_review": True,
    "lost": True,
    "won": False,
}
_REFUND = {"succeeded": True, "failed": False, "canceled": False}
_ENDED = ("canceled", "incomplete_expired")


def check_signature(body: bytes, header: str, secret: str) -> None:
    parts = [part.partition("=") for part in header.split(",")]
    stamps = [value for name, _, value in parts if name.strip() == "t"]
    signatures = [value.encode() for name, _, value in parts if name.strip() == "v1"]
    if not secret or len(stamps) != 1 or not (stamps[0].isascii() and stamps[0].isdigit()):
        raise bad_signature()
    signed = stamps[0].encode() + b"." + body
    wanted = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest().encode()
    # Stripe sends one signature for each secret while a secret changes. Compare all of them.
    if not any([hmac.compare_digest(wanted, one) for one in signatures]):
        raise bad_signature()
    if len(stamps[0]) > 12 or abs(time.time() - int(stamps[0])) > TOLERANCE_SECONDS:
        raise bad_signature()


def _checkout(item: Item, created: Item) -> Fact | None:
    # The invoice pays a subscription. A bank debit is "unpaid" until the money comes.
    if item.text("mode") != "payment" or item.text("payment_status") != "paid":
        return None
    intent = item.text("payment_intent")
    return Paid(
        payment_ref=intent,
        charge_ref=intent,
        order_ref=item.text("id"),
        customer=item.text("customer"),
        order_id=item.order_id("metadata"),
        amount=item.number("amount_total"),
        currency=item.text("currency").upper(),
        paid_at=created.time("created"),
    )


def _invoice(item: Item) -> Fact | None:
    parent = item.data.get("parent")
    if not isinstance(parent, dict) or parent.get("type") != "subscription_details":
        return None
    details = Item(parent).item("subscription_details")
    periods = [
        line.item("period")
        for line in item.item("lines").items("data")
        if isinstance(line.data.get("parent"), dict)
        and line.data["parent"].get("type") == "subscription_item_details"
    ]
    if not periods:
        return None
    # An order has one item. The newest period is the one that this invoice pays.
    period = max(periods, key=lambda one: one.number("end"))
    return Paid(
        payment_ref=item.text("id"),
        subscription_ref=details.text("subscription"),
        customer=item.text("customer"),
        order_id=details.order_id("metadata"),
        amount=item.number("amount_paid"),
        currency=item.text("currency").upper(),
        paid_at=item.item("status_transitions").time("paid_at"),
        start=period.time("start"),
        end=period.time("end"),
    )


def _link(item: Item) -> Fact | None:
    payment = item.item("payment")
    if payment.data.get("type") != "payment_intent":
        return None
    return Link(item.text("invoice"), payment.text("payment_intent"))


def _reversed(item: Item, states: Mapping[str, bool]) -> Fact | None:
    active = states.get(item.text("status"))
    if active is None or item.data.get("payment_intent") is None:
        return None
    return Reversed(
        ref=item.text("id"),
        charge_ref=item.text("payment_intent"),
        amount=item.number("amount"),
        currency=item.text("currency").upper(),
        active=active,
    )


def _fact(kind: str, event: Item) -> Fact | None:
    item = event.item("data").item("object")
    match kind:
        case "checkout.session.completed" | "checkout.session.async_payment_succeeded":
            return _checkout(item, event)
        case "invoice.paid":
            return _invoice(item)
        case "invoice_payment.paid":
            return _link(item)
        case "refund.created" | "refund.updated" | "refund.failed":
            return _reversed(item, _REFUND)
        case (
            "charge.dispute.created"
            | "charge.dispute.updated"
            | "charge.dispute.closed"
            | "charge.dispute.funds_withdrawn"
            | "charge.dispute.funds_reinstated"
        ):
            return _reversed(item, _DISPUTE)
        case "customer.subscription.deleted":
            return Ended(
                subscription_ref=item.text("id"),
                at=item.time("ended_at"),
                customer=item.text("customer"),
                order_id=item.order_id("metadata"),
            )
    return None


def read(body: bytes, headers: Mapping[str, str], secret: str) -> Event:
    check_signature(body, headers.get("stripe-signature", ""), secret)
    event = Item.parse(body)
    kind = event.text("type")
    return Event(event.text("id"), kind, _fact(kind, event))


class Stripe:
    def __init__(
        self, http: httpx2.AsyncClient, secret_key: str, webhook_secret: str, app_url: str
    ) -> None:
        self._http = http
        self._auth = (secret_key, "")
        self._webhook_secret = webhook_secret
        self._app_url = app_url.rstrip("/")

    def read(self, body: bytes, headers: Mapping[str, str]) -> Event:
        return read(body, headers, self._webhook_secret)

    async def _post(self, path: str, key: str, data: dict[str, str]) -> dict[str, object]:
        headers = {"stripe-version": VERSION, "idempotency-key": key}
        return await call(
            self._http, "POST", f"{URL}/{path}", data=data, headers=headers, auth=self._auth
        )

    async def _new_customer(self, billing_id: str) -> str:
        """Stripe asks the person for the address. We send no personal data."""
        data = {"metadata[billing]": billing_id}
        return reference(await self._post("customers", f"customer-{billing_id}", data))

    async def open(self, order: Order, customer: Store) -> Opened:
        found = await customer.get()
        if found is None:
            found = await customer.put(await self._new_customer(order.billing_id))
        page = f"{self._app_url}{order.return_path}?checkout="
        price = "line_items[0][price_data]"
        data = {
            "customer": found,
            "mode": "subscription" if order.period else "payment",
            "line_items[0][quantity]": "1",
            f"{price}[currency]": order.currency.lower(),
            f"{price}[unit_amount]": str(order.amount),
            f"{price}[product_data][name]": order.item_name,
            "metadata[order]": order.id,
            # The amount and the currency must stay as in the order.
            "adaptive_pricing[enabled]": "false",
            "expires_at": str(int(order.expires_at.timestamp())),
            "success_url": f"{page}done",
            "cancel_url": f"{page}cancelled",
        }
        if order.period:
            data[f"{price}[recurring][interval]"] = order.period
            data["subscription_data[metadata][order]"] = order.id
        # The same key and the same values give the same session.
        answer = await self._post("checkout/sessions", f"checkout-{order.id}", data)
        url = reference(answer, "url")
        if not url.startswith("https://"):
            raise unavailable()
        return Opened(reference(answer), url=url)

    async def stop(self, subscription: str) -> None:
        """Ends the renewals now. The paid period does not change, because we keep it."""
        url = f"{URL}/subscriptions/{subscription}"
        headers = {"stripe-version": VERSION}
        try:
            await call(self._http, "DELETE", url, headers=headers, auth=self._auth)
        except ApiError:
            found = await call(self._http, "GET", url, headers=headers, auth=self._auth)
            if found.get("status") not in _ENDED:
                raise
