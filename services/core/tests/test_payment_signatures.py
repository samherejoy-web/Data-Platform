"""The signatures and the events of the two providers. It needs no database."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from payment_events import (
    invoice_payment,
    razorpay_event,
    razorpay_payment,
    razorpay_subscription,
    sign_razorpay,
    sign_stripe,
    stripe_event,
    stripe_invoice,
    stripe_refund,
    stripe_session,
)

from prooflead.errors import ApiError
from prooflead.payments import razorpay, stripe
from prooflead.payments.models import Ended, Link, Paid, Reversed

NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
LATER = NOW + timedelta(days=31)


def refused(call: Any, *values: object) -> str:
    with pytest.raises(ApiError) as error:
        call(*values)
    assert error.value.status == 400
    return error.value.code


def read_stripe(kind: str, item: dict[str, Any]) -> Any:
    body = stripe_event(kind, item, NOW)
    return stripe.read(body, sign_stripe(body), "whsec_1").fact


def read_razorpay(kind: str, **items: dict[str, Any]) -> Any:
    body = razorpay_event(kind, NOW, **items)
    return razorpay.read(body, sign_razorpay(body), "rzp_hook_1").fact


def test_stripe_signatures() -> None:
    body = stripe_event("x.y", {}, NOW, "evt_1")
    good = sign_stripe(body)
    event = stripe.read(body, good, "whsec_1")
    assert (event.id, event.type, event.fact) == ("evt_1", "x.y", None)

    for changed, headers in (
        (body + b" ", good),
        (body, {}),
        (body, {"stripe-signature": ""}),
        (body, {"stripe-signature": "t=,v1="}),
        (body, {"stripe-signature": "t=x,v1=y"}),
        (body, {"stripe-signature": good["stripe-signature"].replace("v1=", "v0=")}),
        (body, {"stripe-signature": good["stripe-signature"] + "é"}),
        (body, sign_stripe(body, "other")),
        (body, sign_stripe(body, "")),
        (body, sign_stripe(body, age=301 + 5)),
        (body, sign_stripe(body, age=-400)),
    ):
        if "é" in headers.get("stripe-signature", ""):
            headers = {"stripe-signature": "t=1,v1=é"}
        assert refused(stripe.read, changed, headers, "whsec_1") == "bad_signature"
    assert stripe.read(body, sign_stripe(body, age=290), "whsec_1").id == "evt_1"


def test_razorpay_signatures() -> None:
    body = razorpay_event("x.y", NOW)
    good = sign_razorpay(body, event="e-1")
    assert razorpay.read(body, good, "rzp_hook_1").id == "e-1"
    for changed, headers in (
        (body + b" ", good),
        (body, {}),
        (body, good | {"x-razorpay-signature": ""}),
        (body, good | {"x-razorpay-signature": "é"}),
        (body, sign_razorpay(body, "other")),
    ):
        assert refused(razorpay.read, changed, headers, "rzp_hook_1") == "bad_signature"


def test_an_empty_secret_accepts_nothing() -> None:
    body = razorpay_event("x.y", NOW)
    assert refused(razorpay.read, body, sign_razorpay(body, ""), "") == "bad_signature"
    assert refused(stripe.read, body, sign_stripe(body, ""), "") == "bad_signature"


def test_a_razorpay_event_without_an_id_has_a_fixed_id() -> None:
    body = razorpay_event("x.y", NOW)
    headers = sign_razorpay(body)
    del headers["x-razorpay-event-id"]
    ids = {razorpay.read(body, headers, "rzp_hook_1").id for _ in range(2)}
    assert len(ids) == 1


@pytest.mark.parametrize("body", [b"", b"[]", b"{", b'"x"', b'{"id": 1}', b"\xff"])
def test_a_signed_body_with_a_bad_form(body: bytes) -> None:
    assert refused(stripe.read, body, sign_stripe(body), "whsec_1") == "bad_event"
    assert refused(razorpay.read, body, sign_razorpay(body), "rzp_hook_1") == "bad_event"


def test_a_bad_item_in_a_known_event() -> None:
    for change in ({"amount_total": "5"}, {"amount_total": True}, {"payment_intent": None}):
        body = stripe_event("checkout.session.completed", stripe_session("cs", 5) | change, NOW)
        assert refused(stripe.read, body, sign_stripe(body), "whsec_1") == "bad_event"


def test_stripe_payments() -> None:
    fact = read_stripe("checkout.session.completed", stripe_session("cs_9", 3900))
    assert fact == Paid(
        payment_ref="pi_cs_9", charge_ref="pi_cs_9", order_ref="cs_9", customer="cus_1",
        amount=3900, currency="USD", paid_at=NOW,
    )  # fmt: skip
    fact = read_stripe("invoice.paid", stripe_invoice("o1", "in_1", 2900, NOW, LATER))
    assert fact == Paid(
        payment_ref="in_1", subscription_ref="sub_1", customer="cus_1", order_id="o1",
        amount=2900, currency="USD", paid_at=NOW, start=NOW, end=LATER,
    )  # fmt: skip
    # A bank debit is not paid yet, and an invoice pays a subscription.
    for change in ({"payment_status": "unpaid"}, {"mode": "subscription"}):
        item = stripe_session("cs_9", 3900, **change)
        assert read_stripe("checkout.session.completed", item) is None
    item = stripe_session("cs_9", 3900)
    assert isinstance(read_stripe("checkout.session.async_payment_succeeded", item), Paid)
    assert (
        read_stripe("invoice.paid", stripe_invoice("o", "in", 5, NOW, LATER, parent=None)) is None
    )


def test_stripe_links_refunds_and_disputes() -> None:
    assert read_stripe("invoice_payment.paid", invoice_payment("in_1", "pi_1")) == Link(
        "in_1", "pi_1"
    )
    active = Reversed("re_1", "pi_1", 100, "USD", True)
    void = Reversed("re_1", "pi_1", 100, "USD", False)
    for status, fact in (
        ("succeeded", active),
        ("failed", void),
        ("canceled", void),
        ("pending", None),
    ):
        item = stripe_refund("re_1", "pi_1", 100, status=status)
        for kind in ("refund.created", "refund.updated", "refund.failed"):
            assert read_stripe(kind, item) == fact
    for status, fact in (
        ("needs_response", active),
        ("under_review", active),
        ("lost", active),
        ("won", void),
        ("warning_needs_response", None),
        ("warning_closed", None),
        ("prevented", None),
    ):
        item = stripe_refund("re_1", "pi_1", 100, status=status)
        assert read_stripe("charge.dispute.updated", item) == fact


def test_stripe_end_of_a_subscription() -> None:
    item = {
        "id": "sub_1", "customer": "cus_1", "metadata": {"order": "o1"},
        "ended_at": int(LATER.timestamp()),
    }  # fmt: skip
    assert read_stripe("customer.subscription.deleted", item) == Ended(
        "sub_1", LATER, "cus_1", "o1"
    )


def test_razorpay_events() -> None:
    payment = razorpay_payment("pay_1", 299900, NOW, order_id="order_1")
    assert read_razorpay("order.paid", payment=payment, order={"id": "order_1"}) == Paid(
        payment_ref="pay_1", charge_ref="pay_1", order_ref="order_1",
        amount=299900, currency="INR", paid_at=NOW,
    )  # fmt: skip
    plan = razorpay_subscription("sub_1", NOW, LATER, notes={"order": "o1"})
    assert read_razorpay("subscription.charged", payment=payment, subscription=plan) == Paid(
        payment_ref="pay_1", charge_ref="pay_1", subscription_ref="sub_1", order_id="o1",
        amount=299900, currency="INR", paid_at=NOW, start=NOW, end=LATER,
    )  # fmt: skip
    for kind in ("subscription.cancelled", "subscription.completed"):
        assert read_razorpay(kind, subscription=plan) == Ended("sub_1", NOW, None, "o1")
    refund = {
        "id": "rfnd_1", "payment_id": "pay_1", "amount": 5, "currency": "INR",
        "status": "processed",
    }  # fmt: skip
    active = Reversed("rfnd_1", "pay_1", 5, "INR", True)
    assert read_razorpay("refund.processed", refund=refund) == active
    assert read_razorpay("refund.created", refund=refund | {"status": "pending"}) is None
    assert read_razorpay("refund.failed", refund=refund | {"status": "failed"}) == Reversed(
        "rfnd_1", "pay_1", 5, "INR", False
    )
    dispute = refund | {"phase": "chargeback", "status": "open"}
    assert read_razorpay("payment.dispute.created", dispute=dispute) == active
    assert read_razorpay("payment.dispute.lost", dispute=dispute | {"status": "lost"}) == active
    won = read_razorpay("payment.dispute.won", dispute=dispute | {"status": "won"})
    assert won == Reversed("rfnd_1", "pay_1", 5, "INR", False)
    # These two are questions of the bank. They take no money.
    for phase in ("fraud", "retrieval"):
        assert read_razorpay("payment.dispute.created", dispute=dispute | {"phase": phase}) is None
    assert read_razorpay("payment.captured", payment=payment) is None


def test_a_fact_has_no_personal_data() -> None:
    fact = read_stripe("checkout.session.completed", stripe_session("cs_9", 3900))
    assert "example.com" not in json.dumps(str(fact))
