"""Checkout, webhooks, credits, plans and refunds with a real database and stub providers."""

import asyncio
import copy
import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from conftest import DatabaseUrls, claims, run_as, scalars, sign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from payment_events import (
    CONTACT,
    EMAIL,
    KEYS,
    Stub,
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
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead import worker
from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.credits import service as credits
from prooflead.db import AccessContext, Database, Role
from prooflead.jobs import WORKER
from prooflead.logging import JsonFormatter
from prooflead.payments.service import add_months, run_due, stop_due

FREE = 25
MEMBER = AccessContext("user-1", "a", Role.member, None, False)
START = datetime(2027, 1, 10, 12, tzinfo=UTC)
RETURN = "/teams/acme/billing"


class Clock:
    def __init__(self) -> None:
        self.now = START

    async def __call__(self, session: object) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    one = Clock()
    monkeypatch.setattr(credits, "clock", one)
    return one


@pytest.fixture
def stub() -> Stub:
    return Stub()


@pytest.fixture
def app(make_settings: Callable[..., Settings], database_urls: DatabaseUrls, stub: Stub) -> FastAPI:
    settings = make_settings(database_url=database_urls.app, **KEYS)
    return create_app(settings, payment_transport=httpx2.MockTransport(stub))


class Shop:
    """The calls of a customer and of the providers."""

    def __init__(self, client: TestClient, clock: Clock, stub: Stub) -> None:
        self.client, self.clock, self.stub = client, clock, stub
        self.number = 0

    def headers(self, role: str = "owner", acc: str | None = "a") -> dict[str, str]:
        return {"authorization": f"Bearer {sign(claims(acc=acc, role=role))}"}

    def checkout(self, role: str = "owner", acc: str = "a", **body: object) -> Any:
        self.number += 1
        body = {"key": f"key-{self.number}", "return_path": RETURN, "country": "US"} | body
        if "plan" in body:
            body = {"period": "month"} | body
        return self.client.post("/v1/payments/checkout", json=body, headers=self.headers(role, acc))

    def buy(self, **body: object) -> dict[str, Any]:
        response = self.checkout(**body)
        assert response.status_code == 200, response.text
        answer: dict[str, Any] = response.json()
        return answer

    def stripe(self, kind: str, item: dict[str, Any], event: str = "", **sign_: Any) -> Any:
        body = stripe_event(kind, item, self.clock.now, event)
        return self.client.post(
            "/v1/webhooks/stripe", content=body, headers=sign_stripe(body, **sign_)
        )

    def razorpay(self, kind: str, event: str | None = None, **items: dict[str, Any]) -> Any:
        body = razorpay_event(kind, self.clock.now, **items)
        headers = sign_razorpay(body, event=event)
        return self.client.post("/v1/webhooks/razorpay", content=body, headers=headers)

    def session(self) -> str:
        """The last Checkout Session of the stub."""
        return next(
            f"cs_{number}"
            for number in range(len(self.stub.calls), 0, -1)
            if self.stub.calls[number - 1][1] == "/v1/checkout/sessions"
        )

    def pack(self, **body: object) -> str:
        """Buys 1,000 credits. Gives the payment intent."""
        self.buy(pack="pack_1000", **body)
        ref = self.session()
        assert ok(self.stripe("checkout.session.completed", stripe_session(ref, 3900)))
        return f"pi_{ref}"

    def invoice(
        self, order: str, ref: str, amount: int = 2900, months: int = 1, **more: Any
    ) -> Any:
        start = more.pop("start", self.clock.now)
        end = add_months(start, months)
        sub = more.pop("sub", "sub_1")
        item = stripe_invoice(order, ref, amount, start, end, **more)
        item["parent"]["subscription_details"]["subscription"] = sub
        return self.stripe("invoice.paid", item)

    def refund(self, ref: str, intent: str, amount: int, **more: Any) -> Any:
        return self.stripe("refund.updated", stripe_refund(ref, intent, amount, **more))

    def total(self, acc: str = "a") -> int:
        found = self.client.get("/v1/credits", headers=self.headers(acc=acc)).json()
        return int(found["total"])

    def state(self, role: str = "billing", acc: str = "a") -> Any:
        response = self.client.get("/v1/payments", headers=self.headers(role, acc))
        assert response.status_code == 200, response.text
        return response.json()

    def plan(self) -> str:
        """The highest plan that the customer paid for."""
        return str(self.state()["plan"])


def ok(response: Any) -> bool:
    assert response.status_code == 200, response.text
    return True


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture
def shop(client: TestClient, clock: Clock, stub: Stub) -> Shop:
    return Shop(client, clock, stub)


async def one(urls: DatabaseUrls, statement: str) -> list[object]:
    return await scalars(urls.superuser, text(statement))


# Checkout


def test_the_country_selects_the_provider(shop: Shop, stub: Stub) -> None:
    us = shop.buy(pack="pack_1000", acc="us")
    assert (us["provider"], us["currency"], us["amount"]) == ("stripe", "USD", 3900)
    assert us["url"].startswith("https://checkout.stripe.com/")
    india = shop.buy(pack="pack_1000", country="IN", acc="in")
    assert (india["provider"], india["currency"], india["amount"]) == ("razorpay", "INR", 299900)
    assert india["key_id"] == "rzp_test_1"
    assert india["order_ref"] == "order_3"
    plan = shop.buy(plan="starter", period="year", country="IN", acc="in")
    assert plan["subscription_ref"].startswith("sub_")

    assert code(shop.checkout(pack="pack_1000", country="FR")) == (422, "country_not_supported")
    assert code(shop.checkout(pack="pack_1000", country=None)) == (422, "country_missing")
    assert stub.paths() == [
        "POST /v1/customers",
        "POST /v1/checkout/sessions",
        "POST /v1/orders",
        "POST /v1/plans",
        "POST /v1/subscriptions",
    ]


def test_the_request_to_stripe(shop: Shop, stub: Stub) -> None:
    order = shop.buy(plan="growth", period="year")["order"]
    _, _, body = stub.calls[-1]
    assert body["mode"] == "subscription"
    assert body["customer"] == "cus_1"
    assert body["line_items[0][price_data][unit_amount]"] == "99000"
    assert body["line_items[0][price_data][currency]"] == "usd"
    assert body["line_items[0][price_data][recurring][interval]"] == "year"
    assert body["line_items[0][quantity]"] == "1"
    assert body["subscription_data[metadata][order]"] == order
    assert body["adaptive_pricing[enabled]"] == "false"
    assert body["success_url"] == f"https://app.example{RETURN}?checkout=done"
    assert body["cancel_url"] == f"https://app.example{RETURN}?checkout=cancelled"
    assert stub.keys[-1] == f"checkout-{order}"
    request = stub.requests[-1]
    assert request.headers["stripe-version"] == "2026-12-16.endive"
    assert request.headers["authorization"].startswith("Basic ")
    # The provider gets no account and no user.
    assert "user-1" not in str(body)
    shop.buy(pack="pack_5000")
    assert stub.paths().count("POST /v1/customers") == 1


def test_the_request_to_razorpay(shop: Shop, stub: Stub) -> None:
    first = shop.buy(plan="starter", country="IN")
    _, _, plan = stub.calls[0]
    assert plan["period"] == "monthly"
    assert plan["interval"] == 1
    assert plan["item"] == {"name": "Starter", "amount": 249900, "currency": "INR"}
    _, _, body = stub.calls[1]
    assert (body["plan_id"], body["total_count"], body["quantity"]) == ("plan_1", 120, 1)
    assert body["notes"] == {"order": first["order"]}
    # The second subscription uses the same plan at the provider.
    shop.buy(plan="starter", country="IN", acc="b")
    assert stub.paths().count("POST /v1/plans") == 1


@pytest.mark.parametrize("role", ["admin", "member"])
def test_only_owner_and_billing_can_pay(shop: Shop, role: str) -> None:
    assert code(shop.checkout(role, pack="pack_1000")) == (403, "forbidden")
    response = shop.client.post("/v1/payments/cancel", headers=shop.headers(role))
    assert code(response) == (403, "forbidden")
    assert shop.stub.calls == []


def test_billing_can_pay_and_a_member_reads_nothing(shop: Shop) -> None:
    assert shop.checkout("billing", pack="pack_1000").status_code == 200
    response = shop.client.get("/v1/payments", headers=shop.headers("member"))
    assert code(response) == (403, "forbidden")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"plan": "starter", "pack": "pack_1000"},
        {"plan": "free"},
        {"plan": "lost"},
        {"pack": "lost"},
        {"plan": "starter", "period": None},
        {"plan": "starter", "period": "week"},
        {"pack": "pack_1000", "period": "month"},
        {"pack": "pack_1000", "amount": 1},
        {"pack": "pack_1000", "return_path": "https://evil.example"},
        {"pack": "pack_1000", "return_path": "//evil.example/billing"},
        {"pack": "pack_1000", "return_path": "/teams/../x/billing"},
    ],
)
def test_a_bad_checkout(shop: Shop, body: dict[str, object]) -> None:
    assert shop.checkout(**body).status_code == 422
    assert shop.stub.calls == []


def test_a_plan_that_is_not_for_sale(shop: Shop) -> None:
    catalog = shop.client.get("/v1/plans", headers=shop.headers()).json()
    catalog["plans"][1]["for_sale"] = False
    new_catalog(shop, catalog)
    assert shop.checkout(plan="starter").status_code == 422


def new_catalog(shop: Shop, catalog: Any) -> None:
    token = sign(claims(sub="staff-1", acc=None, role=None, staff="finance", mfa=True))
    body = {"catalog": catalog, "reason": "New prices"}
    headers = {"authorization": f"Bearer {token}"}
    assert shop.client.post("/v1/admin/plans", json=body, headers=headers).status_code == 201


def test_one_key_makes_one_checkout(shop: Shop, stub: Stub) -> None:
    first = shop.buy(pack="pack_1000", key="same")
    calls = len(stub.calls)
    assert shop.buy(pack="pack_1000", key="same") == first
    assert len(stub.calls) == calls
    assert code(shop.checkout(pack="pack_5000", key="same")) == (409, "key_reused")


def test_an_old_checkout_needs_a_new_key(shop: Shop, clock: Clock) -> None:
    shop.buy(pack="pack_1000", key="same")
    clock.now += timedelta(hours=3)
    assert code(shop.checkout(pack="pack_1000", key="same")) == (409, "checkout_expired")


async def test_many_checkouts_at_the_same_time(shop: Shop, database_urls: DatabaseUrls) -> None:
    body = {"pack": "pack_1000", "country": "US", "return_path": RETURN}

    def send(number: int) -> Any:
        return shop.client.post(
            "/v1/payments/checkout",
            json=body | {"key": f"k{number % 2}"},
            headers=shop.headers(),
        )  # fmt: skip

    with ThreadPoolExecutor(8) as pool:
        answers = [answer.json() for answer in pool.map(send, range(8))]
    assert len({answer["order"] for answer in answers}) == 2
    # The answers for one key are equal.
    assert len({json.dumps(answer) for answer in answers}) == 2
    assert await one(database_urls, "SELECT count(*) FROM core.payment_orders") == [2]


def test_a_provider_that_fails(
    shop: Shop, stub: Stub, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    for status in (400, 500):
        stub.fail = status
        response = shop.checkout(pack="pack_1000", key="same")
        assert code(response) == (502, "provider_unavailable")
        assert EMAIL not in response.text
    stub.fail = None
    # The same key works after the fault.
    assert shop.checkout(pack="pack_1000", key="same").status_code == 200
    assert EMAIL not in caplog.text + capsys.readouterr().out


def test_an_order_at_razorpay_after_a_lost_answer(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls
) -> None:
    """Razorpay refuses a second order with the same receipt."""

    def refuse(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            assert len(request.url.params["receipt"]) <= 40
            return httpx2.Response(200, json={"items": [{"id": "order_old", "amount": 299900}]})
        return httpx2.Response(400, json={"error": {"code": "BAD_REQUEST_ERROR"}})

    settings = make_settings(database_url=database_urls.app, **KEYS)
    app = create_app(settings, payment_transport=httpx2.MockTransport(refuse))
    with TestClient(app) as client:
        shop = Shop(client, Clock(), Stub())
        assert shop.buy(pack="pack_1000", country="IN")["order_ref"] == "order_old"


@pytest.mark.parametrize("missing", ["stripe_secret_key", "stripe_webhook_secret", "app_url"])
def test_without_keys_the_checkout_says_so(
    make_settings: Callable[..., Settings], database_urls: DatabaseUrls, missing: str
) -> None:
    settings = make_settings(database_url=database_urls.app, **(KEYS | {missing: ""}))
    with TestClient(create_app(settings)) as client:
        shop = Shop(client, Clock(), Stub())
        assert code(shop.checkout(pack="pack_1000")) == (503, "payments_not_configured")
        if missing != "app_url":
            assert code(shop.stripe("x.y", {})) == (503, "payments_not_configured")


async def test_a_suspended_account_cannot_pay(shop: Shop, database_urls: DatabaseUrls) -> None:
    await run_as(
        database_urls.superuser,
        "INSERT INTO core.account_settings (account_id, status) VALUES ('a', 'suspended')",
    )
    assert code(shop.checkout(pack="pack_1000")) == (403, "account_suspended")


# Webhooks


def test_a_webhook_needs_a_signature_and_no_token(shop: Shop) -> None:
    shop.buy(pack="pack_1000")
    item = stripe_session(shop.session(), 3900)
    for bad in ({"secret": "other"}, {"age": 400}):
        response = shop.stripe("checkout.session.completed", item, **bad)
        assert code(response) == (400, "bad_signature")
    assert shop.client.post("/v1/webhooks/stripe", content=b"{}").status_code == 400
    assert shop.client.post("/v1/webhooks/other", content=b"{}").status_code in (404, 422)
    assert shop.client.get("/v1/payments").status_code == 401
    assert shop.total() == FREE
    assert ok(shop.stripe("checkout.session.completed", item))
    assert shop.total() == FREE + 1000


def test_a_large_webhook_is_refused(shop: Shop) -> None:
    body = b" " * (1024 * 1024 + 1)
    response = shop.client.post("/v1/webhooks/stripe", content=body, headers=sign_stripe(body))
    assert code(response) == (413, "too_large")


async def test_an_event_counts_one_time(shop: Shop, database_urls: DatabaseUrls) -> None:
    shop.buy(pack="pack_1000")
    item = stripe_session(shop.session(), 3900)
    body = stripe_event("checkout.session.completed", item, shop.clock.now, "evt_1")

    def send(_: int) -> int:
        return shop.client.post(
            "/v1/webhooks/stripe", content=body, headers=sign_stripe(body)
        ).status_code

    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(send, range(6))) == {200}
    # A second event for the same payment also counts nothing.
    assert ok(shop.stripe("checkout.session.completed", item, "evt_2"))
    assert ok(shop.stripe("checkout.session.async_payment_succeeded", item, "evt_3"))
    assert shop.total() == FREE + 1000
    assert await one(database_urls, "SELECT count(*) FROM core.payments") == [1]


@pytest.mark.parametrize("change", [{"amount_total": 3899}, {"currency": "inr"}])
def test_the_amount_and_the_currency_must_agree(shop: Shop, change: dict[str, object]) -> None:
    shop.buy(pack="pack_1000")
    ref = shop.session()
    assert ok(shop.stripe("checkout.session.completed", stripe_session(ref, 3900) | change, "e"))
    assert shop.total() == FREE
    assert shop.state()["payments"] == []
    # A refused event did not count, so the provider can send it again.
    assert ok(shop.stripe("checkout.session.completed", stripe_session(ref, 3900), "e"))
    assert shop.total() == FREE + 1000


async def test_a_different_account_gets_nothing(shop: Shop, database_urls: DatabaseUrls) -> None:
    order = shop.buy(plan="starter")["order"]
    shop.buy(pack="pack_1000")
    ref = shop.session()
    item = stripe_session(ref, 3900, customer="cus_other")
    assert code(shop.stripe("checkout.session.completed", item)) == (400, "wrong_account")
    # The metadata names the order of a different customer.
    assert code(shop.invoice(order, "in_1", customer="cus_other")) == (400, "wrong_account")
    item = stripe_session(ref, 3900, metadata={"order": order})
    assert code(shop.stripe("checkout.session.completed", item)) == (400, "wrong_account")
    for table in ("payments", "payment_events", "payment_lots"):
        assert await one(database_urls, f"SELECT count(*) FROM core.{table}") == [0]  # noqa: S608
    assert shop.total() == FREE


def test_an_unknown_payment_changes_nothing(shop: Shop) -> None:
    assert ok(shop.stripe("checkout.session.completed", stripe_session("cs_unknown", 3900)))
    assert ok(shop.invoice("not-a-uuid", "in_1"))
    assert ok(shop.invoice("6d0f4bb4-3d5e-4c57-8f7f-0d9a4f7d6f10", "in_1"))
    assert ok(shop.razorpay("order.paid", payment=razorpay_payment("p", 5, START, order_id="o")))


def test_razorpay_pack_and_plan(shop: Shop) -> None:
    pack = shop.buy(pack="pack_1000", country="IN")
    payment = razorpay_payment("pay_1", 299900, START, order_id=pack["order_ref"])
    for event in ("e1", "e1", "e2"):
        assert ok(shop.razorpay("order.paid", event, payment=payment, order={"id": "x"}))
    assert shop.total() == FREE + 1000
    plan = shop.buy(plan="starter", country="IN")
    sub = razorpay_subscription(plan["subscription_ref"], START, add_months(START, 1))
    payment = razorpay_payment("pay_2", 249900, START)
    assert ok(shop.razorpay("subscription.activated", subscription=sub))
    assert shop.plan() == "free"
    assert ok(shop.razorpay("subscription.charged", payment=payment, subscription=sub))
    assert (shop.plan(), shop.total()) == ("starter", FREE + 2000)


# The wallet


def test_a_wallet_never_changes_its_currency(shop: Shop) -> None:
    shop.buy(pack="pack_1000", country="US")
    dollars = shop.session()
    # Before the first payment, the customer can correct the country.
    rupees = shop.buy(pack="pack_1000", country="IN")
    payment = razorpay_payment("pay_1", 299900, START, order_id=rupees["order_ref"])
    assert ok(shop.razorpay("order.paid", payment=payment))
    assert shop.total() == FREE + 1000

    assert code(shop.checkout(pack="pack_1000", country="US")) == (409, "currency_fixed")
    assert shop.buy(pack="pack_1000", country=None)["currency"] == "INR"
    # The customer pays the first checkout too. Staff must return this money.
    assert ok(shop.stripe("checkout.session.completed", stripe_session(dollars, 3900)))
    assert shop.total() == FREE + 1000
    state = shop.state()
    assert (state["country"], state["currency"]) == ("IN", "INR")


# Credits


async def test_a_pack_lasts_twelve_months(shop: Shop, database_urls: DatabaseUrls) -> None:
    shop.pack()
    found = await one(database_urls, "SELECT ends_at FROM core.credit_ledger WHERE source = 'pack'")
    assert found == [datetime(2028, 1, 10, 12, tzinfo=UTC)]


async def test_the_credits_come_from_the_pinned_version(
    shop: Shop, database_urls: DatabaseUrls
) -> None:
    order = shop.buy(plan="starter")["order"]
    catalog = shop.client.get("/v1/plans", headers=shop.headers()).json()
    changed = copy.deepcopy(catalog)
    changed["plans"][1] |= {"monthly_credits": 7, "month": {"inr": 100, "usd": 100}}
    new_catalog(shop, changed)
    card = "jsonb_set(card, '{rollover_months}', '5')"
    await run_as(
        database_urls.superuser,
        "INSERT INTO core.rate_versions (card, created_by, reason)"  # noqa: S608
        f" SELECT {card}, 'test', 'longer rollover' FROM core.rate_versions",
    )
    assert ok(shop.invoice(order, "in_1"))
    assert shop.total() == FREE + 1000
    found = await one(database_urls, "SELECT ends_at FROM core.credit_ledger WHERE source = 'plan'")
    # One month, and one more month.
    assert found == [datetime(2027, 3, 10, 12, tzinfo=UTC)]


async def test_a_yearly_plan_gives_credits_each_month(
    shop: Shop, clock: Clock, database: Database, database_urls: DatabaseUrls
) -> None:
    clock.now = datetime(2027, 1, 31, 12, tzinfo=UTC)
    order = shop.buy(plan="starter", period="year")["order"]
    assert ok(shop.invoice(order, "in_1", 29000, months=12))
    assert shop.total() == FREE + 1000
    await run_due(database)
    assert shop.total() == FREE + 1000
    # February has no day 31.
    clock.now = datetime(2027, 2, 28, 12, tzinfo=UTC)
    await run_due(database)
    await run_due(database)
    assert shop.total() == FREE + 2000
    # A worker that stopped for months gives only the credits that did not end.
    clock.now = datetime(2027, 6, 1, tzinfo=UTC)
    await run_due(database)
    assert shop.total() == FREE + 2000
    months = await one(database_urls, "SELECT month FROM core.payment_lots ORDER BY month")
    assert months == [0, 1, 3, 4]
    clock.now = datetime(2028, 1, 1, tzinfo=UTC)
    await run_due(database)
    assert (await one(database_urls, "SELECT max(month) FROM core.payment_lots")) == [11]
    assert shop.plan() == "starter"


def test_add_months() -> None:
    last = datetime(2027, 1, 31, 12, tzinfo=UTC)
    assert add_months(last, 1) == datetime(2027, 2, 28, 12, tzinfo=UTC)
    assert add_months(last, 2) == datetime(2027, 3, 31, 12, tzinfo=UTC)
    assert add_months(last, 12) == datetime(2028, 1, 31, 12, tzinfo=UTC)
    assert add_months(last, 13) == datetime(2028, 2, 29, 12, tzinfo=UTC)


# Plans


def renew(shop: Shop, order: str, ref: str, months: int) -> Any:
    return shop.invoice(order, ref, start=add_months(START, months))


async def account_plan(urls: DatabaseUrls) -> list[object]:
    return await one(urls, "SELECT plan FROM core.account_settings WHERE account_id = 'a'")


async def test_a_failed_renewal_has_three_days_of_grace(
    shop: Shop, clock: Clock, stub: Stub, database: Database, database_urls: DatabaseUrls
) -> None:
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    assert await account_plan(database_urls) == ["starter"]
    providers = shop.client.app.state.providers  # type: ignore[attr-defined]

    clock.now = add_months(START, 1) + timedelta(days=2, hours=23)
    assert ok(shop.stripe("invoice.payment_failed", {"id": "in_2"}))
    await run_due(database)
    assert await account_plan(database_urls) == ["starter"]
    assert shop.state()["plans"][0]["status"] == "past_due"

    clock.now = add_months(START, 1) + timedelta(days=3)
    await run_due(database)
    assert await account_plan(database_urls) == ["free"]
    assert shop.state()["plans"] == []
    # The provider must not take money after that.
    assert await stop_due(database, providers) == 1
    assert stub.paths()[-1] == "DELETE /v1/subscriptions/sub_1"
    assert await stop_due(database, providers) == 0
    # The money came at the last moment, so the customer gets the period.
    clock.now += timedelta(hours=1)
    assert ok(renew(shop, order, "in_2", 1))
    assert await account_plan(database_urls) == ["starter"]
    assert shop.state()["plans"][0]["renews"] is False


async def test_a_renewal_in_time(
    shop: Shop, clock: Clock, database: Database, database_urls: DatabaseUrls
) -> None:
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    clock.now = add_months(START, 1) + timedelta(hours=1)
    assert ok(renew(shop, order, "in_2", 1))
    clock.now += timedelta(days=10)
    await run_due(database)
    assert await account_plan(database_urls) == ["starter"]
    assert shop.total() == FREE + 2000


async def test_a_renewal_before_the_first_payment(
    shop: Shop, clock: Clock, database_urls: DatabaseUrls
) -> None:
    order = shop.buy(plan="starter")["order"]
    clock.now = add_months(START, 1)
    assert ok(renew(shop, order, "in_2", 1))
    assert shop.total() == FREE + 1000
    assert ok(renew(shop, order, "in_1", 0))
    assert shop.total() == FREE + 2000
    assert await account_plan(database_urls) == ["starter"]
    assert shop.state()["plans"][0]["paid_until"] == "2027-03-10T12:00:00Z"


async def test_cancel_keeps_the_paid_period(
    shop: Shop, clock: Clock, stub: Stub, database: Database, database_urls: DatabaseUrls
) -> None:
    def cancel() -> Any:
        return shop.client.post("/v1/payments/cancel", headers=shop.headers("billing"))

    assert code(cancel()) == (404, "not_found")
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    for _ in range(2):
        found = cancel().json()["plans"]
        assert [(plan["status"], plan["renews"]) for plan in found] == [("ending", False)]
    actions = "SELECT action FROM core.audit_log ORDER BY id"
    assert await one(database_urls, actions) == ["payment.plan", "payment.cancel"]
    assert await stop_due(database, shop.client.app.state.providers) == 1  # type: ignore[attr-defined]
    assert stub.paths()[-1] == "DELETE /v1/subscriptions/sub_1"

    clock.now = add_months(START, 1) - timedelta(seconds=1)
    await run_due(database)
    assert await account_plan(database_urls) == ["starter"]
    # No grace, because no renewal failed.
    clock.now = add_months(START, 1)
    await run_due(database)
    assert await account_plan(database_urls) == ["free"]


async def test_the_stop_at_the_provider_tries_again(
    shop: Shop, stub: Stub, database: Database
) -> None:
    providers = shop.client.app.state.providers  # type: ignore[attr-defined]
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    shop.client.post("/v1/payments/cancel", headers=shop.headers())
    stub.fail = 500
    assert await stop_due(database, providers) == 0
    # The provider stopped it before, so it refuses a second stop.
    stub.fail, stub.stopped = 404, True
    assert await stop_due(database, providers) == 1


async def test_the_provider_ends_a_plan(
    shop: Shop, clock: Clock, stub: Stub, database: Database, database_urls: DatabaseUrls
) -> None:
    """The end comes before the payment event."""
    order = shop.buy(plan="starter")["order"]
    item = {
        "id": "sub_1", "customer": "cus_1", "metadata": {"order": order},
        "ended_at": int((START + timedelta(days=1)).timestamp()),
    }  # fmt: skip
    assert ok(shop.stripe("customer.subscription.deleted", item))
    assert ok(shop.invoice(order, "in_1"))
    assert shop.state()["plans"][0]["renews"] is False
    assert await stop_due(database, shop.client.app.state.providers) == 0  # type: ignore[attr-defined]
    clock.now = add_months(START, 1)
    await run_due(database)
    assert await account_plan(database_urls) == ["free"]


@pytest.mark.parametrize("newest_first", [False, True])
async def test_a_change_to_a_different_plan(
    shop: Shop,
    clock: Clock,
    stub: Stub,
    database: Database,
    database_urls: DatabaseUrls,
    newest_first: bool,
) -> None:
    old = shop.buy(plan="starter")["order"]
    if not newest_first:
        assert ok(shop.invoice(old, "in_1"))
        assert code(shop.checkout(plan="starter")) == (409, "already_subscribed")
    clock.now = START + timedelta(days=10)
    new = shop.buy(plan="growth")["order"]
    assert ok(shop.invoice(new, "in_2", 9900, sub="sub_2"))
    if newest_first:
        assert ok(shop.invoice(old, "in_1", start=START))
    assert shop.total() == FREE + 6000
    assert await account_plan(database_urls) == ["growth"]
    # Only the new plan continues.
    assert {plan["plan"]: plan["renews"] for plan in shop.state()["plans"]} == {
        "starter": False,
        "growth": True,
    }
    assert await stop_due(database, shop.client.app.state.providers) == 1  # type: ignore[attr-defined]
    assert stub.paths()[-1] == "DELETE /v1/subscriptions/sub_1"


async def test_a_lower_plan_starts_after_the_higher_one(
    shop: Shop, clock: Clock, database: Database, database_urls: DatabaseUrls
) -> None:
    high = shop.buy(plan="growth")["order"]
    assert ok(shop.invoice(high, "in_1", 9900))
    clock.now = START + timedelta(days=10)
    low = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(low, "in_2", sub="sub_2"))
    assert await account_plan(database_urls) == ["growth"]
    clock.now = add_months(START, 1)
    await run_due(database)
    assert await account_plan(database_urls) == ["starter"]


async def test_a_plan_that_staff_gave_stays(
    shop: Shop, clock: Clock, database: Database, database_urls: DatabaseUrls
) -> None:
    await run_as(
        database_urls.superuser,
        "INSERT INTO core.account_settings (account_id, plan) VALUES ('a', 'growth')",
    )
    # The page shows the plan that the account can use, also without a payment.
    assert (shop.state()["current_plan"], shop.plan()) == ("growth", "free")
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    assert await account_plan(database_urls) == ["growth"]
    assert (shop.state()["current_plan"], shop.plan()) == ("growth", "starter")
    clock.now = add_months(START, 2)
    await run_due(database)
    assert await account_plan(database_urls) == ["growth"]


async def test_a_paid_plan_comes_back_after_a_lower_one(
    shop: Shop, database_urls: DatabaseUrls
) -> None:
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    # Staff saved an old page.
    await run_as(database_urls.superuser, "UPDATE core.account_settings SET plan = 'free'")
    assert ok(renew(shop, order, "in_2", 1))
    assert await account_plan(database_urls) == ["starter"]


# Refunds and disputes


def test_a_refund_takes_back_the_credits_one_time(shop: Shop) -> None:
    intent = shop.pack()
    # Two refund objects for the full amount cannot take more than the payment gave.
    for ref in ("re_1", "re_1", "re_2"):
        assert ok(shop.refund(ref, intent, 3900))
    assert shop.total() == FREE
    assert shop.state()["payments"][0]["status"] == "returned"


def test_a_part_of_a_refund_takes_a_part(shop: Shop) -> None:
    intent = shop.pack()
    assert ok(shop.refund("re_1", intent, 1950))
    assert shop.total() == FREE + 500
    assert shop.state()["payments"][0]["status"] == "partly_returned"
    assert ok(shop.refund("re_2", intent, 1950))
    assert shop.total() == FREE


async def use(database: Database, amount: int, key: str = "c") -> None:
    async with database.session(MEMBER) as session:
        await credits.charge(session, "a", amount, key, "user-1")


async def test_a_refund_takes_only_what_remains(shop: Shop, database: Database) -> None:
    intent = shop.pack()
    await use(database, 800)
    assert ok(shop.refund("re_1", intent, 3900))
    # The free credits are not from this payment.
    assert shop.total() == FREE
    second = shop.pack()
    assert second != intent
    assert ok(shop.refund("re_1", intent, 3900))
    assert shop.total() == FREE + 1000


async def test_a_refund_waits_for_an_open_hold(
    shop: Shop, clock: Clock, database: Database
) -> None:
    intent = shop.pack()
    async with database.session(MEMBER) as session:
        held = await credits.hold(session, "a", 900, "h", "user-1")
    assert ok(shop.refund("re_1", intent, 3900))
    assert shop.total() == 900
    async with database.session(MEMBER) as session:
        await credits.charge(session, "a", 300, "c", "user-1", held)
        await credits.release(session, held)
    clock.now += timedelta(hours=1)
    for _ in range(2):
        await run_due(database)
        # The charge used 300 credits of the pack, and the refund took the other 700.
        assert shop.total() == FREE


def test_a_refund_before_its_payment(shop: Shop) -> None:
    shop.buy(pack="pack_1000")
    ref = shop.session()
    assert ok(shop.refund("re_1", f"pi_{ref}", 3900))
    assert ok(shop.stripe("checkout.session.completed", stripe_session(ref, 3900)))
    assert shop.total() == FREE
    assert shop.state()["payments"][0]["status"] == "returned"


@pytest.mark.parametrize(
    "order_of_events", ["pay link refund", "refund link pay", "link refund pay"]
)
async def test_a_refund_of_a_plan_in_any_order(
    shop: Shop, database_urls: DatabaseUrls, order_of_events: str
) -> None:
    order = shop.buy(plan="starter")["order"]
    for step in order_of_events.split():
        if step == "pay":
            assert ok(shop.invoice(order, "in_1"))
        elif step == "link":
            item = invoice_payment("in_1", "pi_1")
            assert ok(shop.stripe("invoice_payment.paid", item))
        else:
            assert ok(shop.refund("re_1", "pi_1", 2900))
    assert shop.total() == FREE
    assert await account_plan(database_urls) in ([], ["free"])
    assert shop.state()["plans"] == []


async def test_a_refund_of_a_yearly_plan_stops_its_months(
    shop: Shop, clock: Clock, database: Database
) -> None:
    order = shop.buy(plan="starter", period="year")["order"]
    assert ok(shop.invoice(order, "in_1", 29000, months=12))
    assert ok(shop.stripe("invoice_payment.paid", invoice_payment("in_1", "pi_1")))
    assert ok(shop.refund("re_1", "pi_1", 29000))
    clock.now = add_months(START, 1)
    await run_due(database)
    assert shop.total() == FREE


def test_a_dispute_that_we_win_gives_the_credits_back(shop: Shop) -> None:
    intent = shop.pack()

    def dispute(kind: str, status: str) -> None:
        item = stripe_refund("du_1", intent, 3900, status=status)
        assert ok(shop.stripe(f"charge.dispute.{kind}", item))

    dispute("created", "needs_response")
    assert shop.total() == FREE
    dispute("closed", "won")
    assert shop.total() == FREE + 1000
    # The first event comes again, and late.
    dispute("created", "needs_response")
    assert shop.total() == FREE + 1000
    # A refund after that takes the returned credits.
    assert ok(shop.refund("re_1", intent, 3900))
    assert shop.total() == FREE


def test_a_dispute_and_a_refund_take_one_time(shop: Shop) -> None:
    intent = shop.pack()
    shop.pack()
    item = stripe_refund("du_1", intent, 3900, status="lost")
    assert ok(shop.stripe("charge.dispute.closed", item))
    assert ok(shop.refund("re_1", intent, 3900))
    assert shop.total() == FREE + 1000


# Data and rights


async def test_no_payment_data_is_stored_or_logged(
    shop: Shop, database_urls: DatabaseUrls, caplog: pytest.LogCaptureFixture
) -> None:
    order = shop.buy(plan="starter")["order"]
    assert ok(shop.invoice(order, "in_1"))
    assert ok(shop.invoice(order, "in_9", 1))
    shop.pack()

    async def rows(table: str) -> str:
        return str(await one(database_urls, f"SELECT t::text FROM core.{table} t"))  # noqa: S608

    stored = ""
    for table in ("billing_accounts", "payments", "payment_orders", "payment_events", "jobs"):
        stored += await rows(table)
    assert "in_1" in stored
    audit = await rows("audit_log")
    assert "payment.plan" in audit
    logs = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "payment event not counted" in logs
    for private in (EMAIL, CONTACT, *KEYS.values()):
        if private != KEYS["app_url"]:
            assert private not in stored + audit + logs
    for private in ("in_1", "in_9", "cus_", "2900", order):
        assert private not in audit + logs


def test_an_account_gives_its_billing_country(shop: Shop, database_urls: DatabaseUrls) -> None:
    """The country comes before the first contact value, also without a payment."""

    def put(country: str, **who: Any) -> Any:
        body = {"country": country}
        return shop.client.put("/v1/billing-country", json=body, headers=shop.headers(**who))

    assert put("FR", role="member").status_code == 403
    assert put("fr").status_code == put("ZZ").status_code == 422
    assert put("CA").json()["country"] == "CA"
    assert code(shop.checkout(pack="pack_1000", country=None)) == (422, "country_not_supported")
    assert put("FR", role="billing").json()["country"] == "FR"
    # A person cannot leave a refused country with one more click.
    assert code(put("US")) == (403, "country_refused")
    assert code(shop.checkout(pack="pack_1000", country="US")) == (403, "country_refused")
    assert put("FR").status_code == 200
    assert put("US", acc="b").status_code == 200
    query = "SELECT target || ' ' || (after ->> 'country') FROM core.audit_log ORDER BY id"
    rows = asyncio.run(scalars(database_urls.superuser, text(query)))
    assert rows == ["account:a CA", "account:a FR", "account:b US"]


def test_the_country_stays_after_a_payment(shop: Shop) -> None:
    shop.pack()
    body = {"country": "IN"}
    answer = shop.client.put("/v1/billing-country", json=body, headers=shop.headers())
    assert code(answer) == (409, "currency_fixed")


async def test_a_customer_session_only_reads(shop: Shop, database: Database) -> None:
    """An order gives credits, so a customer must not write its price or its end."""
    shop.pack()
    owner = AccessContext("user-1", "a", Role.owner, None, False)
    for change in (
        "INSERT INTO core.billing_accounts (account_id, country) VALUES ('a', 'US')"
        " ON CONFLICT (account_id) DO UPDATE SET country = 'IN'",
        "INSERT INTO core.payments (account_id, order_id, provider, payment_ref, amount, currency,"
        " paid_at, period_start) SELECT account_id, id, provider, 'x', 1, 'USD', now(), now()"
        " FROM core.payment_orders",
    ):
        with pytest.raises(DBAPIError, match="row-level security"):
            async with database.session(owner) as session:
                await session.execute(text(change))
    async with database.session(owner) as session:
        seen = await session.scalar(text("SELECT count(*) FROM core.payment_orders"))
        change = "UPDATE core.payment_orders SET access_until = now() RETURNING id"
        assert (seen, (await session.execute(text(change))).all()) == (1, [])


async def test_an_account_sees_only_its_payments(shop: Shop, database: Database) -> None:
    shop.pack()
    empty = shop.state(acc="b")
    assert empty == {
        "country": None, "currency": None, "plan": "free", "current_plan": "free", "plans": [],
        "payments": [],
    }  # fmt: skip
    paid = shop.state()["payments"]
    assert [(row["item"], row["amount"], row["status"]) for row in paid] == [
        ("pack_1000", 3900, "paid")
    ]
    async with database.session(MEMBER) as session:
        for table in ("payment_events", "payment_reversals", "payment_links", "provider_plans"):
            count = text(f"SELECT count(*) FROM core.{table}")  # noqa: S608
            assert await session.scalar(count) == 0
    async with database.session(WORKER) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.payment_events")) == 1


async def test_the_worker_continues_after_a_payment_fault(
    database: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    third = asyncio.Event()
    calls = 0

    async def fail(database: Database) -> int:
        nonlocal calls
        calls += 1
        if calls == 3:
            third.set()
        raise RuntimeError(EMAIL)

    monkeypatch.setattr(worker, "settle_due_payments", fail)
    monkeypatch.setattr(worker, "PAYMENT_SECONDS", 0)
    with caplog.at_level(logging.ERROR):
        task = asyncio.create_task(worker.settle_payments(database, None))  # type: ignore[arg-type]
        async with asyncio.timeout(5):
            await third.wait()
        task.cancel()
    assert EMAIL not in caplog.text
