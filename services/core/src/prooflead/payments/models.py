"""The bodies of the payment routes, and the facts that the events of the providers hold."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from prooflead.control.models import Country
from prooflead.credits.models import Key
from prooflead.errors import ApiError
from prooflead.plans.models import PlanKey

# The largest time that a provider can send: the year 9999.
_LAST_TIME = 253_000_000_000


class ProviderName(StrEnum):
    stripe = "stripe"
    razorpay = "razorpay"


class Period(StrEnum):
    month = "month"
    year = "year"


class CountryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: Country


class CheckoutIn(BaseModel):
    """A plan with its period, or a pack. The price is not here, because the server knows it."""

    model_config = ConfigDict(extra="forbid")

    plan: PlanKey | None = None
    pack: PlanKey | None = None
    period: Period | None = None
    # Necessary for the first checkout. Later, null means the stored country.
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None = None
    # The page of our web app that Stripe opens at the end.
    return_path: Annotated[str, StringConstraints(pattern=r"^/teams/[A-Za-z0-9_-]{1,100}/billing$")]
    key: Key

    @model_validator(mode="after")
    def check(self) -> Self:
        if (self.plan is None) == (self.pack is None):
            raise ValueError("give a plan or a pack")
        if (self.plan is None) != (self.period is None):
            raise ValueError("a plan has a period, and a pack has none")
        return self


class CheckoutOut(BaseModel):
    """Stripe: open `url`. Razorpay: open its checkout with `key_id` and the reference."""

    order: str
    provider: ProviderName
    amount: int
    currency: str
    url: str | None = None
    key_id: str | None = None
    order_ref: str | None = None
    subscription_ref: str | None = None


class PlanRow(BaseModel):
    plan: str
    period: Period
    amount: int
    currency: str
    # active, past_due (the renewal did not come) or ending (it does not renew)
    status: str
    renews: bool
    paid_until: datetime


class PaymentRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    item: str
    period: Period | None
    amount: int
    currency: str
    # paid, partly_returned or returned (a refund or a dispute)
    status: str
    paid_at: datetime


class PaymentsOut(BaseModel):
    country: str | None
    currency: str | None
    # The highest plan of `plans`, or free.
    plan: str
    # The plan that the account can use now. Staff can give a plan without a payment.
    current_plan: str
    plans: list[PlanRow]
    payments: list[PaymentRow]


# Facts. They have no personal data, because the adapters read only these values.


@dataclass(frozen=True)
class Paid:
    """Money that came for one of our orders."""

    # The payment of the provider. It counts one time.
    payment_ref: str
    amount: int
    currency: str
    paid_at: datetime
    # The reference that refunds and disputes use. A Link gives it if it is not here.
    charge_ref: str | None = None
    # One of these two finds our order.
    order_ref: str | None = None
    subscription_ref: str | None = None
    customer: str | None = None
    # Our order ID from the metadata. It is not a proof: the stored values must agree with it.
    order_id: str | None = None
    # The period of a plan.
    start: datetime | None = None
    end: datetime | None = None


@dataclass(frozen=True)
class Link:
    """The reference that refunds and disputes of this payment use."""

    payment_ref: str
    charge_ref: str


@dataclass(frozen=True)
class Reversed:
    """A refund or a dispute. If it is not active, the money stays with us."""

    ref: str
    charge_ref: str
    amount: int
    currency: str
    active: bool


@dataclass(frozen=True)
class Ended:
    """The provider makes no more payments for this subscription."""

    subscription_ref: str
    at: datetime
    customer: str | None = None
    order_id: str | None = None


Fact = Paid | Link | Reversed | Ended


@dataclass(frozen=True)
class Event:
    id: str
    type: str
    # None: this event is not important for us.
    fact: Fact | None


def bad_signature() -> ApiError:
    return ApiError(400, "bad_signature", "The signature is not valid.")


class Item:
    """Reads JSON of a provider. A value of the wrong type gives an error without the value."""

    def __init__(self, data: object) -> None:
        if not isinstance(data, dict):
            raise ApiError(400, "bad_event", "The event has a different form.")
        self.data: dict[str, Any] = data

    @classmethod
    def parse(cls, body: bytes) -> Self:
        try:
            return cls(json.loads(body))
        except ValueError:
            # The error of json holds the body, so it must not go on.
            raise ApiError(400, "bad_event", "The event has a different form.") from None

    def _value(self, name: str, kind: type) -> Any:
        value = self.data.get(name)
        # A boolean is an integer in Python.
        if not isinstance(value, kind) or isinstance(value, bool):
            raise ApiError(400, "bad_event", "The event has a different form.")
        return value

    def text(self, name: str) -> str:
        value: str = self._value(name, str)
        if not 0 < len(value) <= 255 or "\x00" in value:
            raise ApiError(400, "bad_event", "The event has a different form.")
        return value

    def number(self, name: str) -> int:
        value: int = self._value(name, int)
        if not 0 <= value < 2**63:
            raise ApiError(400, "bad_event", "The event has a different form.")
        return value

    def time(self, name: str) -> datetime:
        return datetime.fromtimestamp(min(self.number(name), _LAST_TIME), UTC)

    def item(self, name: str) -> "Item":
        return Item(self.data.get(name))

    def items(self, name: str) -> "list[Item]":
        return [Item(value) for value in self._value(name, list)]

    def order_id(self, name: str) -> str | None:
        """Our order ID in the metadata. Razorpay sends an empty list if there is no metadata."""
        data = self.data.get(name)
        value = data.get("order") if isinstance(data, dict) else None
        return value if isinstance(value, str) else None
