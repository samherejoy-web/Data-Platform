import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.storage import S3Storage


def storage_state(settings: Settings) -> str:
    with TestClient(create_app(settings)) as client:
        state: str = client.get("/health/ready").json()["checks"]["storage"]
        return state


async def test_put_and_get(make_settings: Callable[..., Settings], bucket: dict[str, str]) -> None:
    storage = S3Storage(make_settings(**bucket))

    await storage.put("one.png", b"first")
    await storage.put("one.png", b"second")

    assert await storage.get("one.png") == b"second"
    assert await storage.get("two.png") is None
    assert await storage.exists("one.png")
    assert not await storage.exists("two.png")


async def test_get_without_a_bucket_finds_nothing(
    make_settings: Callable[..., Settings], bucket: dict[str, str]
) -> None:
    storage = S3Storage(make_settings(**bucket | {"s3_bucket": "prooflead-test-missing"}))

    assert await storage.get("one.png") is None


@pytest.fixture
def strict_server() -> Iterator[tuple[str, list[str]]]:
    """An S3 server that does not make a bucket on the first put. SeaweedFS does."""
    calls: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self) -> None:
            self.rfile.read(int(self.headers.get("content-length", 0)))
            path = self.path.partition("?")[0]
            missing = path != "/new-bucket/" and "/new-bucket/" not in calls
            calls.append(path)
            self.send_response(404 if missing else 200)
            self.send_header("etag", '"1"')
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever).start()
    yield f"http://127.0.0.1:{server.server_port}", calls
    server.shutdown()
    server.server_close()


async def test_the_first_put_makes_the_bucket(
    make_settings: Callable[..., Settings], strict_server: tuple[str, list[str]]
) -> None:
    endpoint, calls = strict_server
    storage = S3Storage(make_settings(s3_endpoint=endpoint, s3_bucket="new-bucket"))

    await storage.put("one.png", b"1")

    assert calls == ["/new-bucket/one.png", "/new-bucket/", "/new-bucket/one.png"]


def test_ready_reports_live_storage(
    make_settings: Callable[..., Settings], bucket: dict[str, str]
) -> None:
    assert storage_state(make_settings(**bucket)) == "up"
    assert storage_state(make_settings(**bucket | {"s3_bucket": "prooflead-test-missing"})) == "up"


@pytest.mark.parametrize("name", ["s3_access_key", "s3_secret_key"])
def test_ready_reports_a_wrong_storage_key(
    make_settings: Callable[..., Settings], bucket: dict[str, str], name: str
) -> None:
    assert storage_state(make_settings(**bucket | {name: "wrong"})) == "down"
