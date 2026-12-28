"""File storage. The rest of the service uses only put, get, exists and delete."""

from contextlib import suppress
from datetime import timedelta
from typing import Any, Protocol

import httpx2
import obstore
from obstore.store import AzureStore, ObjectStore, S3Store

from prooflead.config import Settings

_CLIENT: Any = {"allow_http": True, "timeout": "10s"}
_RETRY: Any = {"max_retries": 2, "retry_timeout": timedelta(seconds=10)}


class Storage(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes | None:
        """The data, or None if the key does not exist."""

    async def exists(self, key: str) -> bool:
        """The same question without a read of the data."""

    async def delete(self, key: str) -> None:
        """Removes the data. A key that does not exist is not a fault."""


class CloudStorage:
    """The part that is the same for each cloud."""

    def __init__(self, store: ObjectStore) -> None:
        self._store = store

    async def put(self, key: str, data: bytes) -> None:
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


class S3Storage(CloudStorage):
    def __init__(self, settings: Settings) -> None:
        access: dict[str, Any] = {}
        # Without an endpoint this is AWS. Without a key, the machine has a role of its own.
        if settings.s3_endpoint:
            access["endpoint"] = settings.s3_endpoint
        if settings.s3_access_key.get_secret_value():
            access["access_key_id"] = settings.s3_access_key.get_secret_value()
            access["secret_access_key"] = settings.s3_secret_key.get_secret_value()
        self._bucket = S3Store(
            settings.s3_bucket,
            region=settings.s3_region,
            client_options=_CLIENT,
            retry_config=_RETRY,
            **access,
        )
        super().__init__(self._bucket)

    async def put(self, key: str, data: bytes) -> None:
        try:
            await super().put(key, data)
        except FileNotFoundError:
            await self._create_bucket()
            await super().put(key, data)

    async def _create_bucket(self) -> None:
        # The client has no call for this. An empty path is the address of the bucket.
        url = await obstore.sign_async(self._bucket, "PUT", "", timedelta(seconds=60))
        async with httpx2.AsyncClient(trust_env=False) as client:
            response = await client.put(url)
        # 409: another request made the bucket first.
        if response.status_code != 409:
            response.raise_for_status()


class AzureStorage(CloudStorage):
    """Azure Blob Storage. The container must exist, because Terraform makes it."""

    def __init__(self, settings: Settings) -> None:
        access: dict[str, Any] = {}
        if settings.azure_endpoint:
            access["endpoint"] = settings.azure_endpoint
        if settings.azure_key.get_secret_value():
            access["account_key"] = settings.azure_key.get_secret_value()
        super().__init__(
            AzureStore(
                settings.azure_container,
                account_name=settings.azure_account,
                client_options=_CLIENT,
                retry_config=_RETRY,
                **access,
            )
        )


def make_storage(settings: Settings) -> CloudStorage:
    return AzureStorage(settings) if settings.storage == "azure" else S3Storage(settings)
