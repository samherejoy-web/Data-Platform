"""Settings from environment variables with the prefix PL_."""

from typing import Literal, Self
from urllib.parse import unquote, urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The secrets in .env.example. They are public, so only local and test can use them.
EXAMPLE_SECRETS = frozenset(
    {
        "local-only-postgres-password",
        "local-only-owner-password",
        "local-only-app-password",
        "local-only-s3-access-key",
        "local-only-s3-secret-key",
    }
)


def load_public_key(pem: str) -> Ed25519PublicKey | None:
    """The Ed25519 key in PEM text, or None if there is none.

    The text "\\n" counts as a line break, so that the key fits on one line.
    """
    try:
        key = load_pem_public_key(pem.replace("\\n", "\n").encode())
    except (ValueError, UnsupportedAlgorithm):
        return None
    return key if isinstance(key, Ed25519PublicKey) else None


class Settings(BaseSettings):
    # hide_input_in_errors keeps secret values out of start-up errors.
    model_config = SettingsConfigDict(env_prefix="PL_", hide_input_in_errors=True)

    env: Literal["local", "test", "staging", "production"]
    # URLs can hold a password, so repr does not show them.
    database_url: str = Field(repr=False)
    # Only migrations use this URL. The application container does not get it.
    migration_database_url: str = Field(default="", repr=False)
    redis_url: str = Field(repr=False)
    opensearch_url: str = ""  # Empty means that OpenSearch is off.
    s3_endpoint: str
    s3_bucket: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    # Checks the tokens of the web app. Without it, no token passes.
    token_public_key: str = ""

    @model_validator(mode="after")
    def need_a_public_key(self) -> Self:
        # Local work and tests can have no key. A value that is not a key is always a fault.
        needed = self.env not in ("local", "test") or self.token_public_key != ""
        if needed and load_public_key(self.token_public_key) is None:
            raise ValueError("Set PL_TOKEN_PUBLIC_KEY to an Ed25519 public key in PEM format")
        return self

    @model_validator(mode="after")
    def reject_public_secrets(self) -> Self:
        if self.env in ("local", "test"):
            return self
        secrets = {
            "database_url": unquote(urlsplit(self.database_url).password or ""),
            "s3_access_key": self.s3_access_key.get_secret_value(),
            "s3_secret_key": self.s3_secret_key.get_secret_value(),
        }
        if self.migration_database_url:
            password = urlsplit(self.migration_database_url).password or ""
            secrets["migration_database_url"] = unquote(password)
        bad = [name for name, value in secrets.items() if not value or value in EXAMPLE_SECRETS]
        if bad:
            raise ValueError(f"Replace the example or empty secret in: {', '.join(bad)}")
        return self
