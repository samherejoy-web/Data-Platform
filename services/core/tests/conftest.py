import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

import httpx2
import jwt
import obstore
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from obstore.store import S3Store
from sqlalchemy import TextClause, make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.db import Database

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"

# Nothing listens on port 1, so every connection there fails at once.
CLOSED = "127.0.0.1:1"


def new_key_pair() -> tuple[Ed25519PrivateKey, str]:
    """A new key pair for one test. The public key is PEM text."""
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private, public.decode()


# The key pair of the web app in the tests.
PRIVATE_KEY, PUBLIC_KEY = new_key_pair()


@dataclass(frozen=True)
class At:
    """A time in seconds from now. The test calculates it when it makes the token."""

    seconds: float
    kind: type = int


def claims(**changes: object) -> dict[str, Any]:
    """The claims of a good token. A change with the value ... removes the claim."""
    now = int(time.time())
    values: dict[str, Any] = {
        "iss": "prooflead-web",
        "aud": "prooflead-core",
        "sub": "user-1",
        "acc": "a",
        "role": "member",
        "staff": None,
        "mfa": False,
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
    }
    for name, value in changes.items():
        values[name] = value.kind(now + value.seconds) if isinstance(value, At) else value
    return {name: value for name, value in values.items() if value is not ...}


def sign(payload: dict[str, Any], key: Ed25519PrivateKey = PRIVATE_KEY) -> str:
    return jwt.encode(payload, key, algorithm="EdDSA")


def signed(**changes: object) -> Callable[[httpx2.Request], httpx2.Request]:
    """Client auth that signs a new token for each request, so that no token gets old."""

    def add(request: httpx2.Request) -> httpx2.Request:
        request.headers["authorization"] = f"Bearer {sign(claims(**changes))}"
        return request

    return add


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    def make(**overrides: object) -> Settings:
        values: dict[str, object] = {
            "env": "test",
            "database_url": f"postgresql+asyncpg://u:p@{CLOSED}/db",
            "migration_database_url": f"postgresql+asyncpg://u:p@{CLOSED}/db",
            "redis_url": f"redis://{CLOSED}/0",
            "opensearch_url": "",
            "s3_endpoint": f"http://{CLOSED}",
            "s3_bucket": "test-bucket",
            "s3_access_key": "test-access",
            "s3_secret_key": "test-secret",
            "token_public_key": PUBLIC_KEY,
        }
        return Settings.model_validate(values | overrides)

    return make


@pytest.fixture
def app(make_settings: Callable[..., Settings]) -> FastAPI:
    return create_app(make_settings())


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def signed_in(client: TestClient) -> None:
    client.auth = signed()


@dataclass(frozen=True)
class DatabaseUrls:
    app: str  # pl_app
    owner: str  # pl_owner
    superuser: str


async def run_as(url: str, *statements: str) -> None:
    """Runs each statement on its own, outside a transaction."""
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def scalars(url: str, statement: TextClause) -> list[object]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return list(await connection.scalars(statement))
    finally:
        await engine.dispose()


def _server_url(variable: str) -> str:
    # No skip: a test run without a database must not look like a pass.
    url = os.environ.get(variable)
    if not url:
        pytest.fail(f"{variable} is not set. Run make test-core.", pytrace=False)
    return url


def alembic_config(owner_url: str) -> Config:
    config = Config(ALEMBIC_INI)
    config.attributes["url"] = owner_url
    return config


@pytest.fixture(scope="session")
def make_database() -> Iterator[Callable[..., DatabaseUrls]]:
    """Makes empty databases for the tests, and drops them after the run."""
    servers = [
        make_url(_server_url(name))
        for name in (
            "PL_TEST_DATABASE_URL",
            "PL_TEST_MIGRATION_DATABASE_URL",
            "PL_TEST_SUPERUSER_DATABASE_URL",
        )
    ]
    maintenance = servers[2].render_as_string(hide_password=False)
    names: list[str] = []

    def make(template: str = "template1") -> DatabaseUrls:
        name = f"prooflead_test_{uuid.uuid4().hex[:12]}"
        asyncio.run(
            run_as(
                maintenance,
                f"CREATE DATABASE {name} TEMPLATE {template}",
                f"GRANT CREATE ON DATABASE {name} TO pl_owner",
                # The run drops this database at the end, so a commit does not wait for the disk.
                f"ALTER DATABASE {name} SET synchronous_commit = off",
            )
        )
        names.append(name)
        return DatabaseUrls(
            *(url.set(database=name).render_as_string(hide_password=False) for url in servers)
        )

    yield make
    for name in names:
        asyncio.run(run_as(maintenance, f"DROP DATABASE {name} WITH (FORCE)"))


@pytest.fixture(scope="session")
def migrated_database(
    make_database: Callable[..., DatabaseUrls], migrated_template: str
) -> DatabaseUrls:
    return make_database(migrated_template)


@pytest.fixture(scope="session")
def migrated_template(make_database: Callable[..., DatabaseUrls]) -> str:
    """The name of a migrated database that no test opens. A copy is faster than the migrations."""
    urls = make_database()
    command.upgrade(alembic_config(urls.owner), "head")
    return str(make_url(urls.owner).database)


@pytest.fixture
def own_database(
    make_database: Callable[..., DatabaseUrls], migrated_template: str
) -> DatabaseUrls:
    """A database that a test can change. The other tests do not see it."""
    return make_database(migrated_template)


async def remove_test_rows(urls: DatabaseUrls) -> None:
    """Leaves the rows that the migrations made, and no others."""
    await run_as(
        urls.superuser,
        "SET session_replication_role = replica",  # The triggers that refuse changes stay off.
        "TRUNCATE core.account_settings, core.saved_views, core.audit_log, core.field_defs,"
        " core.credit_ledger, core.credit_lots, core.credit_holds, core.credit_limits,"
        " core.credit_changes, core.deliveries, core.delivery_companies, core.reveals,"
        " core.exports, core.export_rows,"
        " core.billing_accounts, core.payment_orders, core.payments,"
        " core.payment_lots, core.payment_links, core.payment_reversals, core.payment_events,"
        " core.provider_plans, core.bounce_items, core.bounce_reports,"
        " core.email_checks, core.suppressions, core.suppression_reversals,"
        " core.account_suppressions, core.opt_outs, core.api_keys, core.api_calls,"
        " core.oauth_clients, core.oauth_requests, core.oauth_tokens,"
        " core.company_logos",
        "DELETE FROM core.plan_versions WHERE created_by <> 'system'",
        "DELETE FROM core.rate_versions WHERE created_by <> 'system'",
        # The first version is from a migration. close-markets.sql also writes one as the system.
        "DELETE FROM core.gate_versions WHERE id > (SELECT min(id) FROM core.gate_versions)",
        "DELETE FROM core.brand_versions WHERE version <> 1",
        "UPDATE core.brand_versions SET status = 'published'",
    )


async def clear_records(urls: DatabaseUrls) -> None:
    """Empties the tables of the records. Only the tests that use them need this.

    These tables have many partitions, so TRUNCATE is slow. A DELETE of few rows is fast.
    """
    await run_as(
        urls.superuser,
        "DELETE FROM core.company_closure",
        "DELETE FROM core.record_keys",
        "DELETE FROM core.record_hashes",
        "DELETE FROM core.people",
        "DELETE FROM core.companies",
    )


@pytest.fixture
def database_urls(migrated_database: DatabaseUrls) -> DatabaseUrls:
    """The migrated database without the rows of an earlier test."""
    asyncio.run(remove_test_rows(migrated_database))
    return migrated_database


@pytest.fixture
async def database(database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    # One connection, so that each session reuses it.
    one = Database(database_urls.app, pool_size=1, max_overflow=0)
    yield one
    await one.dispose()


@pytest.fixture(scope="session")
def bucket() -> Iterator[dict[str, str]]:
    """The settings for real storage with a bucket for this run. The defaults are the local ones."""
    settings = {
        "s3_endpoint": os.environ.get("PL_TEST_S3_ENDPOINT", "http://127.0.0.1:8333"),
        "s3_bucket": f"prooflead-test-{uuid.uuid4().hex[:12]}",
        "s3_access_key": os.environ.get("PL_TEST_S3_ACCESS_KEY", "local-only-s3-access-key"),
        "s3_secret_key": os.environ.get("PL_TEST_S3_SECRET_KEY", "local-only-s3-secret-key"),
    }
    store = S3Store(
        settings["s3_bucket"],
        endpoint=settings["s3_endpoint"],
        access_key_id=settings["s3_access_key"],
        secret_access_key=settings["s3_secret_key"],
        region="us-east-1",
        client_options={"allow_http": True},
    )

    def change_bucket(method: Literal["PUT", "DELETE"]) -> None:
        url = obstore.sign(store, method, "", timedelta(seconds=60))
        httpx2.request(method, url, trust_env=False).raise_for_status()

    change_bucket("PUT")
    yield settings
    for page in store.list():
        store.delete([item["path"] for item in page])
    change_bucket("DELETE")


def search_url() -> str:
    """The OpenSearch for the tests. Each test uses its own index names there."""
    return os.environ.get("PL_TEST_OPENSEARCH_URL", "http://127.0.0.1:9200")
