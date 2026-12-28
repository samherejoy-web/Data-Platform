import base64
import hashlib
import hmac
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2
import pytest
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.storage import AzureStorage, S3Storage, make_storage


def storage_state(settings: Settings) -> str:
    with TestClient(create_app(settings)) as client:
        state: str = client.get("/health/ready").json()["checks"]["storage"]
        return state


# The public name and key of the Azurite emulator.
AZURE = {
    "storage": "azure",
    "azure_account": "devstoreaccount1",
    "azure_key": (
        "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
    ),
}


@pytest.fixture
def azure() -> dict[str, str]:
    """A new container in Azurite. Terraform makes the container of a real cloud."""
    server = os.environ.get("PL_TEST_AZURE_URL")
    if not server:
        pytest.skip("Set PL_TEST_AZURE_URL to the address of Azurite")
    account, name = AZURE["azure_account"], f"test-{uuid.uuid4().hex[:12]}"
    day, version = formatdate(usegmt=True), "2023-11-03"
    resource = f"/{account}/{account}/{name}\nrestype:container"
    signed = f"PUT{chr(10) * 12}x-ms-date:{day}\nx-ms-version:{version}\n{resource}"
    key = base64.b64decode(AZURE["azure_key"])
    mark = base64.b64encode(hmac.digest(key, signed.encode(), hashlib.sha256)).decode()
    answer = httpx2.put(
        f"{server}/{account}/{name}?restype=container",
        headers={
            "x-ms-date": day,
            "x-ms-version": version,
            "authorization": f"SharedKey {account}:{mark}",
        },
    )
    assert answer.status_code == 201, answer.text
    return AZURE | {"azure_container": name, "azure_endpoint": f"{server}/{account}"}


@pytest.mark.parametrize("kind", ["bucket", "azure"])
async def test_each_storage_does_the_same(
    make_settings: Callable[..., Settings], request: pytest.FixtureRequest, kind: str
) -> None:
    storage = make_storage(make_settings(**request.getfixturevalue(kind)))
    assert isinstance(storage, AzureStorage if kind == "azure" else S3Storage)

    await storage.put("one/a.png", b"first")
    await storage.put("one/a.png", b"second")

    assert await storage.get("one/a.png") == b"second"
    assert await storage.get("two.png") is None
    assert await storage.exists("one/a.png")
    assert not await storage.exists("two.png")
    await storage.check()
    await storage.delete("one/a.png")
    await storage.delete("one/a.png")
    assert await storage.get("one/a.png") is None


async def test_azure_reports_a_wrong_key(
    make_settings: Callable[..., Settings], azure: dict[str, str]
) -> None:
    wrong = base64.b64encode(b"wrong").decode()
    storage = make_storage(make_settings(**azure | {"azure_key": wrong}))
    with pytest.raises(Exception, match=r"(?i)auth"):
        await storage.check()


@pytest.mark.parametrize(
    "values", [{"s3_bucket": ""}, {"storage": "azure"}, {"storage": "azure", "azure_account": "a"}]
)
def test_an_incomplete_storage_stops_the_start(
    make_settings: Callable[..., Settings], values: dict[str, str]
) -> None:
    with pytest.raises(ValueError, match="Set PL_"):
        make_settings(**values)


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
