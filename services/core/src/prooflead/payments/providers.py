"""The providers that have all their settings."""

import httpx2

from prooflead.config import Settings
from prooflead.errors import ApiError
from prooflead.payments.models import ProviderName
from prooflead.payments.razorpay import Razorpay
from prooflead.payments.stripe import Stripe


class Providers:
    def __init__(
        self, settings: Settings, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self._http = httpx2.AsyncClient(trust_env=False, transport=transport)
        self._known: dict[ProviderName, Stripe | Razorpay] = {}
        key = settings.stripe_secret_key.get_secret_value()
        secret = settings.stripe_webhook_secret.get_secret_value()
        # Without the webhook secret, a customer could pay and get nothing.
        if key and secret and settings.app_url:
            self._known[ProviderName.stripe] = Stripe(self._http, key, secret, settings.app_url)
        key = settings.razorpay_key_secret.get_secret_value()
        secret = settings.razorpay_webhook_secret.get_secret_value()
        if settings.razorpay_key_id and key and secret:
            self._known[ProviderName.razorpay] = Razorpay(
                self._http, settings.razorpay_key_id, key, secret
            )

    def get(self, name: ProviderName) -> Stripe | Razorpay:
        if name not in self._known:
            raise ApiError(503, "payments_not_configured", "Payments are not available yet.")
        return self._known[name]

    @property
    def razorpay_key(self) -> str | None:
        """The public key that the browser needs."""
        found = self._known.get(ProviderName.razorpay)
        return found.key_id if isinstance(found, Razorpay) else None

    async def close(self) -> None:
        await self._http.aclose()
