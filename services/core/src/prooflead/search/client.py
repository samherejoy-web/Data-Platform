"""Calls to OpenSearch. An error never has the query or the answer in it."""

import json
from collections.abc import Iterable
from typing import Any

import httpx2

TIMEOUT_SECONDS = 30


class SearchDown(Exception):
    """OpenSearch does not answer, or it is too busy."""


class SearchRefused(Exception):
    """OpenSearch does not accept the request. This is a fault in our code."""

    def __init__(self, status: int, kind: str) -> None:
        super().__init__(f"{status} {kind}")
        self.status = status


class SearchClient:
    def __init__(
        self,
        url: str,
        prefix: str = "",
        timeout: float = TIMEOUT_SECONDS,
        shards: int = 1,
        replicas: int = 0,
    ) -> None:
        """`prefix` comes before the name of each index, so that tests can share a server.

        A new index of people gets this number of shards and copies.
        """
        self.prefix, self.shards, self.replicas = prefix, shards, replicas
        self._http = httpx2.AsyncClient(
            base_url=url.rstrip("/"), trust_env=False, timeout=httpx2.Timeout(timeout)
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def request(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        content = None if body is None else json.dumps(body).encode()
        return await self._send(method, path, content, "application/json")

    async def bulk(self, lines: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """The result of each action."""
        content = b"".join(json.dumps(line).encode() + b"\n" for line in lines)
        answer = await self._send("POST", "/_bulk", content, "application/x-ndjson")
        return [next(iter(item.values())) for item in answer["items"]]

    async def _send(
        self, method: str, path: str, content: bytes | None, kind: str
    ) -> dict[str, Any]:
        try:
            response = await self._http.request(
                method, path, content=content, headers={"content-type": kind}
            )
            answer = response.json() if response.content else {}
        except (httpx2.HTTPError, ValueError) as error:
            raise SearchDown(type(error).__name__) from None
        if response.status_code == 429 or response.status_code >= 500:
            raise SearchDown(str(response.status_code))
        if response.status_code >= 400:
            # The type is a fixed word. The reason can hold values, so it stays out.
            fault = answer.get("error") if isinstance(answer, dict) else None
            found = fault.get("type") if isinstance(fault, dict) else None
            raise SearchRefused(response.status_code, str(found or "error"))
        return dict(answer)
