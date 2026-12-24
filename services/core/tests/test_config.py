from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError

from prooflead.config import EXAMPLE_SECRETS, Settings

ENV_EXAMPLE = Path(__file__).parents[3] / ".env.example"


def example_values() -> dict[str, str]:
    lines = ENV_EXAMPLE.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def production(make_settings: Callable[..., Settings], **overrides: object) -> Settings:
    real: dict[str, object] = {
        "env": "production",
        "database_url": "postgresql+asyncpg://u:Rq7-long-random@db/prooflead",
        "migration_database_url": "postgresql+asyncpg://u:Rq7-long-random@db/prooflead",
        "s3_access_key": "Zk3-long-random",
        "s3_secret_key": "Mv9-long-random",
    }
    return make_settings(**(real | overrides))


def test_production_accepts_real_secrets(make_settings: Callable[..., Settings]) -> None:
    assert production(make_settings).env == "production"


@pytest.mark.parametrize(
    ("field", "variable"),
    [
        ("s3_access_key", "PL_S3_ACCESS_KEY"),
        ("s3_secret_key", "PL_S3_SECRET_KEY"),
        ("database_url", "PL_DATABASE_URL"),
        ("migration_database_url", "PL_MIGRATION_DATABASE_URL"),
    ],
)
@pytest.mark.parametrize("env", ["staging", "production"])
def test_production_rejects_defaults(
    make_settings: Callable[..., Settings], env: str, field: str, variable: str
) -> None:
    with pytest.raises(ValidationError, match=field) as raised:
        production(make_settings, env=env, **{field: example_values()[variable]})

    assert example_values()[variable] not in str(raised.value)


def test_production_rejects_an_empty_secret(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValidationError, match="s3_secret_key"):
        production(make_settings, s3_secret_key="")


def test_every_example_password_is_known() -> None:
    values = example_values()
    secrets = {
        value for name, value in values.items() if name.endswith(("_PASSWORD", "_KEY")) and value
    }
    url_passwords = {
        urlsplit(value).password for name, value in values.items() if name.endswith("DATABASE_URL")
    }

    assert secrets | url_passwords <= EXAMPLE_SECRETS
    assert {values["PL_OWNER_PASSWORD"], values["PL_APP_PASSWORD"]} <= url_passwords


def test_the_application_does_not_need_the_migration_url(
    make_settings: Callable[..., Settings],
) -> None:
    # The core container does not get the password of the schema owner.
    assert production(make_settings, migration_database_url="").migration_database_url == ""


def test_settings_read_the_pl_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    for line in example_values().items():
        monkeypatch.setenv(*line)

    settings = Settings()

    assert settings.env == "local"
    assert settings.s3_bucket == example_values()["PL_S3_BUCKET"]


def test_settings_repr_hides_secrets(make_settings: Callable[..., Settings]) -> None:
    text = repr(production(make_settings))

    assert "long-random" not in text
