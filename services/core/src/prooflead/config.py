"""Settings from environment variables with the prefix PL_."""

import re
from typing import Literal, Self
from urllib.parse import unquote, urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from prooflead import keyring
from prooflead.crypto import ContactCipher, read_keys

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
    # Some fields start with "model_". Pydantic keeps this start for itself by default.
    model_config = SettingsConfigDict(
        env_prefix="PL_", hide_input_in_errors=True, protected_namespaces=()
    )

    env: Literal["local", "test", "staging", "production"]
    # URLs can hold a password, so repr does not show them.
    database_url: str = Field(repr=False)
    # Only migrations use this URL. The application container does not get it.
    migration_database_url: str = Field(default="", repr=False)
    redis_url: str = Field(repr=False)
    opensearch_url: str = ""  # Empty means that OpenSearch is off.
    # Comes before the name of each index, so that two installations can share a server.
    opensearch_prefix: str = Field(default="", pattern="^([a-z0-9][a-z0-9_]{0,60})?$")
    # For the next new index. docs/SCALE.md has the calculation. One server has no place for copies.
    search_shards: int = Field(default=1, ge=1, le=100)
    search_replicas: int = Field(default=0, ge=0, le=3)
    storage: Literal["s3", "azure"] = "s3"
    # Empty: Amazon S3. Each other server that speaks S3 needs its address.
    s3_endpoint: str = ""
    s3_region: str = "us-east-1"  # The signature needs a region. A local server ignores it.
    s3_bucket: str = ""
    # Empty is possible only for Amazon S3. Then the machine has a role with the rights.
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    azure_account: str = ""
    azure_container: str = ""
    # Empty: the machine has an identity with the rights.
    azure_key: SecretStr = SecretStr("")
    azure_endpoint: str = ""  # Only for a test server.
    # Checks the tokens of the web app. Without it, no token passes.
    token_public_key: str = ""
    # The keys for contact values, for example "1:HEX". The highest number is for new values.
    data_keys: SecretStr = SecretStr("")
    # With aws or azure, the two values have keys that this key service sealed, as base64 text.
    key_service: Literal["local", "aws", "azure"] = "local"
    key_id: str = ""  # The key in the key service: an ARN, or the address in the Key Vault.
    # Makes the hashes that find duplicates. A change here makes all stored hashes useless.
    hash_key: SecretStr = SecretStr("")

    # The model that changes a sentence into filters. Without a key, the rules do this work.
    model_url: str = "https://api.groq.com/openai/v1"
    model_name: str = ""
    model_key: SecretStr = SecretStr("")

    # The Reacher server that checks email addresses. Without it, each status is Unknown.
    reacher_url: str = ""
    reacher_key: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def need_a_reacher_url(self) -> Self:
        given = self.reacher_url or self.reacher_key.get_secret_value()
        parts = urlsplit(self.reacher_url)
        if given and not (parts.scheme in ("http", "https") and parts.hostname):
            raise ValueError("Set PL_REACHER_URL to an http or https address")
        return self

    # Payments. All values of a provider are necessary, or its checkout gives 503.
    stripe_secret_key: SecretStr = SecretStr("")
    stripe_webhook_secret: SecretStr = SecretStr("")
    razorpay_key_id: str = ""
    razorpay_key_secret: SecretStr = SecretStr("")
    razorpay_webhook_secret: SecretStr = SecretStr("")
    # The address of the web app. Stripe sends the customer back to it.
    app_url: str = Field(default="", pattern="^(https?://[^/?#]+/?)?$")

    @model_validator(mode="after")
    def need_a_model_name(self) -> Self:
        if self.model_key.get_secret_value() and not self.model_name:
            raise ValueError("Set PL_MODEL_NAME, or remove PL_MODEL_KEY")
        return self

    @model_validator(mode="after")
    def need_a_public_key(self) -> Self:
        # Local work and tests can have no key. A value that is not a key is always a fault.
        needed = self.env not in ("local", "test") or self.token_public_key != ""
        if needed and load_public_key(self.token_public_key) is None:
            raise ValueError("Set PL_TOKEN_PUBLIC_KEY to an Ed25519 public key in PEM format")
        return self

    @model_validator(mode="after")
    def need_contact_keys(self) -> Self:
        # Local work and tests can have no keys. Then the import does not work.
        given = self.data_keys.get_secret_value() or self.hash_key.get_secret_value()
        if self.env in ("local", "test") and not given:
            return self
        if self.key_service != "local":
            if not self.key_id:
                raise ValueError("Set PL_KEY_ID to the key of the key service")
            try:
                keyring.split_sealed(self.data_keys.get_secret_value())
                keyring.decode(self.hash_key.get_secret_value())
            except ValueError as error:
                raise ValueError(f"PL_DATA_KEYS or PL_HASH_KEY: {error}") from None
            return self
        try:
            read_keys(self.data_keys.get_secret_value())
        except ValueError as error:
            raise ValueError(f"PL_DATA_KEYS: {error}") from None
        if not re.fullmatch("[0-9a-fA-F]{64}", self.hash_key.get_secret_value()):
            raise ValueError("Set PL_HASH_KEY to 64 hexadecimal digits")
        return self

    def cipher(self) -> ContactCipher | None:
        """None if the settings have no keys. This is possible only for local work and tests."""
        if not self.hash_key.get_secret_value():
            return None
        if self.key_service != "local":
            service = keyring.key_service(self.key_service, self.key_id)
            keys = keyring.split_sealed(self.data_keys.get_secret_value())
            hashing = {1: keyring.decode(self.hash_key.get_secret_value())}
            return ContactCipher(
                keyring.open_keys(service, keys), keyring.open_keys(service, hashing)[1]
            )
        return ContactCipher(
            read_keys(self.data_keys.get_secret_value()),
            bytes.fromhex(self.hash_key.get_secret_value()),
        )

    @model_validator(mode="after")
    def need_a_storage(self) -> Self:
        if self.storage == "azure":
            if not (self.azure_account and self.azure_container):
                raise ValueError("Set PL_AZURE_ACCOUNT and PL_AZURE_CONTAINER")
        elif not self.s3_bucket:
            raise ValueError("Set PL_S3_BUCKET")
        return self

    @model_validator(mode="after")
    def reject_public_secrets(self) -> Self:
        if self.env in ("local", "test"):
            return self
        secrets = {
            "database_url": unquote(urlsplit(self.database_url).password or ""),
        }
        # In a cloud, the machine can have a role in place of a key.
        given = self.s3_access_key.get_secret_value() or self.s3_secret_key.get_secret_value()
        if self.storage == "s3" and (self.s3_endpoint or given):
            secrets["s3_access_key"] = self.s3_access_key.get_secret_value()
            secrets["s3_secret_key"] = self.s3_secret_key.get_secret_value()
        if self.migration_database_url:
            password = urlsplit(self.migration_database_url).password or ""
            secrets["migration_database_url"] = unquote(password)
        bad = [name for name, value in secrets.items() if not value or value in EXAMPLE_SECRETS]
        if bad:
            raise ValueError(f"Replace the example or empty secret in: {', '.join(bad)}")
        return self
