from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from conftest import new_key_pair
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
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
        "token_public_key": new_key_pair()[1],
        "data_keys": f"1:{'ab' * 32}",
        "hash_key": "cd" * 32,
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


def rsa_public_key() -> str:
    public = generate_private_key(public_exponent=65537, key_size=2048).public_key()
    return public.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize("key", ["", "not a key", rsa_public_key()], ids=["empty", "text", "rsa"])
def test_production_needs_an_ed25519_public_key(
    make_settings: Callable[..., Settings], env: str, key: str
) -> None:
    with pytest.raises(ValidationError, match="PL_TOKEN_PUBLIC_KEY"):
        production(make_settings, env=env, token_public_key=key)


def test_the_public_key_can_be_on_one_line(make_settings: Callable[..., Settings]) -> None:
    one_line = new_key_pair()[1].replace("\n", "\\n")

    assert production(make_settings, token_public_key=one_line).env == "production"


@pytest.mark.parametrize("env", ["local", "test"])
def test_local_work_needs_no_public_key(make_settings: Callable[..., Settings], env: str) -> None:
    assert make_settings(env=env, token_public_key="").token_public_key == ""


@pytest.mark.parametrize("env", ["local", "test"])
@pytest.mark.parametrize("key", [" ", "not a key", rsa_public_key()], ids=["space", "text", "rsa"])
def test_a_bad_public_key_stops_local_work(
    make_settings: Callable[..., Settings], env: str, key: str
) -> None:
    with pytest.raises(ValidationError, match="PL_TOKEN_PUBLIC_KEY"):
        make_settings(env=env, token_public_key=key)


@pytest.mark.parametrize(
    ("field", "value"),
    [("data_keys", ""), ("data_keys", "1:zz"), ("hash_key", ""), ("hash_key", "zz")],
)
def test_production_needs_the_keys_for_contact_values(
    make_settings: Callable[..., Settings], field: str, value: str
) -> None:
    with pytest.raises(ValidationError, match=f"PL_{field.upper()}") as raised:
        production(make_settings, **{field: value})
    assert "zz" not in str(raised.value)


def test_local_work_can_start_without_the_keys(make_settings: Callable[..., Settings]) -> None:
    assert make_settings(env="local").cipher() is None
    assert production(make_settings).cipher() is not None


def test_only_one_of_the_two_keys_is_an_error(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValidationError, match="PL_HASH_KEY"):
        make_settings(env="local", data_keys=f"1:{'ab' * 32}")
