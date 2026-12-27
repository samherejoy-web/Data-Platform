"""File storage. The rest of the service uses only put, get, exists and delete."""

from contextlib import suppress
from datetime import timedelta
from typing import Protocol

import httpx2
import obstore
from obstore.store import S3Store

from prooflead.config import Settings


class Storage(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes | None:
        """The data, or None if the key does not exist."""

    async def exists(self, key: str) -> bool:
        """The same question without a read of the data."""

    async def delete(self, key: str) -> None:
        """Removes the data. A key that does not exist is not a fault."""


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self._store = S3Store(
            settings.s3_bucket,
            endpoint=settings.s3_endpoint,
            access_key_id=settings.s3_access_key.get_secret_value(),
            secret_access_key=settings.s3_secret_key.get_secret_value(),
            region="us-east-1",  # The signature needs a region. A local server ignores it.
            client_options={"allow_http": True, "timeout": "10s"},
            retry_config={"max_retries": 2, "retry_timeout": timedelta(seconds=10)},
        )

    async def put(self, key: str, data: bytes) -> None:
        try:
            await obstore.put_async(self._store, key, data, use_multipart=False)
        except FileNotFoundError:
            await self._create_bucket()
            await obstore.put_async(self._store, key, data, use_multipart=False)

    async def get(self, key: str) -> bytes | None:
        try:
            result = await obstore.get_async(self._store, key)
        except FileNotFoundError:
            return None
        return bytes(await result.bytes_async())

    async def exists(self, key: str) -> bool:
        try:
            await obstore.head_async(self._store, key)
        except FileNotFoundError:
            return False
        return True

    async def delete(self, key: str) -> None:
        # A server can answer 404 for a missing key.
        with suppress(FileNotFoundError):
            await obstore.delete_async(self._store, key)

    async def check(self) -> None:
        """Fails if the server is down or refuses our key. A missing bucket is not a fault."""
        await self.get("health-check")

    async def _create_bucket(self) -> None:
        # The client has no call for this. An empty path is the address of the bucket.
        url = await obstore.sign_async(self._store, "PUT", "", timedelta(seconds=60))
        async with httpx2.AsyncClient(trust_env=False) as client:
            response = await client.put(url)
        # 409: another request made the bucket first.
        if response.status_code != 409:
            response.raise_for_status()
