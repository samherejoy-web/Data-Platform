"""The common parts of the two providers: the order, the errors and the HTTP call."""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx2

from prooflead.errors import ApiError
from prooflead.payments.models import Period

log = logging.getLogger("prooflead.payments")

CALL_SECONDS = 3


@dataclass(frozen=True)
class Order:
    """The values of a stored order that a provider needs."""

    id: str
    # A random ID of the customer. The provider does not get the ID of the account.
    billing_id: str
    item_name: str
    period: Period | None
    amount: int
    currency: str
    created_at: datetime
    expires_at: datetime
    return_path: str


@dataclass(frozen=True)
class Opened:
    """The references of the provider for an order."""

    provider_ref: str
    url: str | None = None
    subscription_ref: str | None = None


class Store(Protocol):
    """Keeps a reference that more than one order uses: a Stripe customer or a Razorpay plan."""

    async def get(self) -> str | None: ...

    async def put(self, ref: str) -> str:
        """Gives the stored reference. It is a different one if another request was first."""
        ...


def unavailable() -> ApiError:
    return ApiError(
        502, "provider_unavailable", "The payment service does not answer. Try again later."
    )


async def call(http: httpx2.AsyncClient, method: str, url: str, **options: Any) -> dict[str, Any]:
    """The JSON answer. The log has the status only, because an answer can hold personal data."""
    try:
        response = await http.request(method, url, timeout=CALL_SECONDS, **options)
        data = response.json() if response.is_success else None
    except (httpx2.HTTPError, ValueError) as error:
        log.warning("payment provider failed", extra={"error": type(error).__name__})
        raise unavailable() from None
    if not isinstance(data, dict):
        log.warning("payment provider refused", extra={"status": response.status_code})
        raise unavailable()
    return data


def reference(data: dict[str, Any], name: str = "id") -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise unavailable()
    return value
