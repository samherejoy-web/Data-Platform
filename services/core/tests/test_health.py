import os
import socket
import time
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.config import Settings


@pytest.fixture
def silent_server() -> Iterator[str]:
    """A port that accepts connections and never answers."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(16)
        yield f"127.0.0.1:{server.getsockname()[1]}"


def test_live(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_each_dependency(client: TestClient) -> None:
    started = time.monotonic()
    response = client.get("/health/ready")

    assert time.monotonic() - started < 3
    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "checks": {
            "database": "down",
            "redis": "down",
            "storage": "down",
            "opensearch": "skipped",
        },
    }


def test_ready_checks_opensearch_when_configured(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(opensearch_url="http://127.0.0.1:1")
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")

    assert response.json()["checks"]["opensearch"] == "down"


def test_ready_answers_in_time_when_dependencies_hang(
    make_settings: Callable[..., Settings], silent_server: str
) -> None:
    settings = make_settings(
        database_url=f"postgresql+asyncpg://u:p@{silent_server}/db",
        redis_url=f"redis://{silent_server}/0",
        s3_endpoint=f"http://{silent_server}",
        opensearch_url=f"http://{silent_server}",
    )
    with TestClient(create_app(settings)) as client:
        started = time.monotonic()
        response = client.get("/health/ready")

    assert time.monotonic() - started < 3
    assert set(response.json()["checks"].values()) == {"down"}


@pytest.mark.skipif(
    "PL_TEST_DATABASE_URL" not in os.environ,
    reason="needs PostgreSQL: run make test-core",
)
def test_ready_reports_a_live_database(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(database_url=os.environ["PL_TEST_DATABASE_URL"])
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")

    assert response.json()["checks"]["database"] == "up"
    assert response.status_code == 503  # The other dependencies stay down.
