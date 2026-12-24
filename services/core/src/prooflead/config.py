"""Settings from environment variables with the prefix PL_."""

from typing import Literal, Self
from urllib.parse import unquote, urlsplit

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
    token_public_key: str = ""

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
