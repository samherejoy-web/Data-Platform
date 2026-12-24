"""The core service application."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from prooflead.auth import TokenMiddleware
from prooflead.config import Settings, load_public_key
from prooflead.db import Database
from prooflead.errors import add_error_handlers
from prooflead.fields import routes as fields
from prooflead.logging import RequestMiddleware, configure_logging
from prooflead.rates import routes as rates
from prooflead.views import routes as views

CHECK_TIMEOUT_SECONDS = 2

log = logging.getLogger("prooflead.health")


async def _check_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _check_redis(url: str) -> None:
    async with Redis.from_url(url) as client:
        await client.ping()


async def _check_storage(endpoint: str) -> None:
    # An S3 server refuses an anonymous request. Any answer below 500 shows that it runs.
    async with httpx2.AsyncClient(trust_env=False) as client:
        response = await client.get(endpoint)
    if response.status_code >= 500:
        response.raise_for_status()


async def _check_opensearch(url: str) -> None:
    async with httpx2.AsyncClient(trust_env=False) as client:
        response = await client.get(f"{url.rstrip('/')}/_cluster/health")
    response.raise_for_status()
    if response.json()["status"] == "red":
        raise RuntimeError("cluster is red")


async def _probe(dependency: str, check: Awaitable[None]) -> str:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await check
    except Exception as error:
        log.warning(
            "dependency down", extra={"dependency": dependency, "error": type(error).__name__}
        )
        return "down"
    return "up"


def create_app(settings: Settings) -> FastAPI:
    configure_logging()
    # The health check opens a new connection each time. Requests use a pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    database = Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()
        await database.dispose()

    # No public API documents: only health and brand routes can work without a token.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.database = database
    # The last middleware runs first. So each refusal gets a request ID and a log line.
    app.add_middleware(TokenMiddleware, key=load_public_key(settings.token_public_key))
    app.add_middleware(RequestMiddleware)
    add_error_handlers(app)
    app.include_router(views.router)
    app.include_router(fields.router)
    app.include_router(rates.router)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        probes = {
            "database": _check_database(engine),
            "redis": _check_redis(settings.redis_url),
            "storage": _check_storage(settings.s3_endpoint),
        }
        if settings.opensearch_url:
            probes["opensearch"] = _check_opensearch(settings.opensearch_url)
        results = await asyncio.gather(*(_probe(name, check) for name, check in probes.items()))
        checks = {"opensearch": "skipped"} | dict(zip(probes, results, strict=True))
        ok = "down" not in checks.values()
        return JSONResponse(
            {"status": "ok" if ok else "degraded", "checks": checks},
            status_code=200 if ok else 503,
        )

    return app


def app_from_env() -> FastAPI:
    """The factory that uvicorn calls."""
    return create_app(Settings())
