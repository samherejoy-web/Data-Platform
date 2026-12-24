from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.config import Settings

# Nothing listens on port 1, so every connection there fails at once.
CLOSED = "127.0.0.1:1"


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
            "token_public_key": "",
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
