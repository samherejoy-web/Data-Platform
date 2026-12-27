"""Events and stub servers of the payment providers. The forms are from their documents."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs

import httpx2

KEYS = {
    "stripe_secret_key": "sk_test_1",
    "stripe_webhook_secret": "whsec_1",
    "razorpay_key_id": "rzp_test_1",
    "razorpay_key_secret": "rzp_secret_1",
    "razorpay_webhook_secret": "rzp_hook_1",
    "app_url": "https://app.example",
}
# Personal data that the providers put in their events.
EMAIL = "gaurav.kumar@example.com"
CONTACT = "+919876543210"


def stamp(at: datetime) -> int:
    return int(at.timestamp())


def sign_stripe(body: bytes, secret: str = "whsec_1", age: int = 0) -> dict[str, str]:  # noqa: S107
    at = int(time.time()) - age
    digest = hmac.new(secret.encode(), f"{at}.".encode() + body, hashlib.sha256).hexdigest()
    return {"stripe-signature": f"t={at},v1={'0' * 64},v1={digest},v0=abc"}


def sign_razorpay(
    body: bytes,
    secret: str = "rzp_hook_1",  # noqa: S107
    event: str | None = None,
) -> dict[str, str]:
    return {
        "x-razorpay-signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
        "x-razorpay-event-id": event or uuid.uuid4().hex,
    }


def stripe_event(kind: str, item: dict[str, Any], at: datetime, event: str = "") -> bytes:
    return json.dumps(
        {
            "id": event or f"evt_{uuid.uuid4().hex}",
            "object": "event",
            "api_version": "2026-12-16.endive",
            "created": stamp(at),
            "type": kind,
            "data": {"object": item},
        }
    ).encode()


def stripe_session(ref: str, amount: int, **changes: object) -> dict[str, Any]:
    return {
        "id": ref,
        "object": "checkout.session",
        "mode": "payment",
        "payment_status": "paid",
        "amount_total": amount,
        "currency": "usd",
        "customer": "cus_1",
        "customer_details": {"email": EMAIL, "phone": CONTACT},
        "payment_intent": f"pi_{ref}",
        "metadata": {},
    } | changes


def stripe_invoice(
    order: str, ref: str, amount: int, start: datetime, end: datetime, **changes: object
) -> dict[str, Any]:
    details = {"subscription": "sub_1", "metadata": {"order": order}}
    line = {
        "parent": {
            "type": "subscription_item_details",
            "subscription_item_details": {"proration": False},
        },
        "period": {"start": stamp(start), "end": stamp(end)},
    }
    return {
        "id": ref,
        "object": "invoice",
        "amount_paid": amount,
        "currency": "usd",
        "customer": "cus_1",
        "customer_email": EMAIL,
        "parent": {"type": "subscription_details", "subscription_details": details},
        "lines": {"data": [line]},
        "status_transitions": {"paid_at": stamp(start)},
    } | changes


def invoice_payment(invoice: str, intent: str) -> dict[str, Any]:
    return {
        "id": f"inpay_{invoice}",
        "object": "invoice_payment",
        "invoice": invoice,
        "payment": {"type": "payment_intent", "payment_intent": intent},
        "status": "paid",
    }


def stripe_refund(ref: str, intent: str, amount: int, **changes: object) -> dict[str, Any]:
    return {
        "id": ref,
        "object": "refund",
        "amount": amount,
        "currency": "usd",
        "payment_intent": intent,
        "status": "succeeded",
    } | changes


def razorpay_event(kind: str, at: datetime, **items: dict[str, Any]) -> bytes:
    payload = {name: {"entity": item} for name, item in items.items()}
    return json.dumps(
        {"entity": "event", "event": kind, "payload": payload, "created_at": stamp(at)}
    ).encode()


def razorpay_payment(ref: str, amount: int, at: datetime, **changes: object) -> dict[str, Any]:
    return {
        "id": ref,
        "entity": "payment",
        "amount": amount,
        "currency": "INR",
        "status": "captured",
        "order_id": None,
        "email": EMAIL,
        "contact": CONTACT,
        "notes": [],
        "created_at": stamp(at),
    } | changes


def razorpay_subscription(
    ref: str, start: datetime | None, end: datetime | None, **changes: object
) -> dict[str, Any]:
    return {
        "id": ref,
        "entity": "subscription",
        "status": "active",
        "current_start": start and stamp(start),
        "current_end": end and stamp(end),
        "notes": [],
    } | changes


class Stub:
    """Answers as the two providers do, and keeps the requests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.keys: list[str | None] = []
        self.requests: list[httpx2.Request] = []
        self.fail: int | None = None
        # The state of a subscription after a cancel request that failed.
        self.stopped = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body: dict[str, Any] = {}
        if request.content:
            if "json" in request.headers["content-type"]:
                body = json.loads(request.content)
            else:
                body = {key: value[0] for key, value in parse_qs(request.content.decode()).items()}
        path = request.url.path
        self.requests.append(request)
        self.calls.append((request.method, path, body))
        self.keys.append(request.headers.get("idempotency-key"))
        if self.fail and request.method != "GET":
            return httpx2.Response(self.fail, json={"error": {"message": f"bad {EMAIL}"}})
        number = len(self.calls)
        if request.method == "GET":
            word = "canceled" if "stripe" in request.url.host else "cancelled"
            return httpx2.Response(200, json={"status": word if self.stopped else "active"})
        answers: dict[str, dict[str, Any]] = {
            "/v1/customers": {"id": "cus_1"},
            "/v1/checkout/sessions": {
                "id": f"cs_{number}",
                "url": f"https://checkout.stripe.com/c/pay/cs_{number}",
            },
            "/v1/orders": {"id": f"order_{number}"},
            "/v1/plans": {"id": f"plan_{number}"},
            "/v1/subscriptions": {"id": f"sub_{number}"},
        }
        return httpx2.Response(200, json=answers.get(path, {"status": "cancelled"}))

    def paths(self) -> list[str]:
        return [f"{method} {path}" for method, path, _ in self.calls]
