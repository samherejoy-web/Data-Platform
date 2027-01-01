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
from starlette.routing import Route

from prooflead import audit_routes
from prooflead.api import oauth
from prooflead.api import routes as api
from prooflead.api.mcp import make_manager
from prooflead.auth import TokenMiddleware
from prooflead.bounces import routes as bounces
from prooflead.brand import routes as brand
from prooflead.companies import routes as companies
from prooflead.config import Settings, load_public_key
from prooflead.control import public as opt_out
from prooflead.control import routes as control
from prooflead.credits import routes as credits
from prooflead.db import Database
from prooflead.delivery import routes as delivery
from prooflead.errors import add_error_handlers
from prooflead.exports import routes as exports
from prooflead.fields import routes as fields
from prooflead.imports import routes as imports
from prooflead.listaudit import routes as list_audits
from prooflead.logging import RequestMiddleware, configure_logging
from prooflead.panel import routes as panel
from prooflead.payments import routes as payments
from prooflead.payments.providers import Providers
from prooflead.plans import routes as plans
from prooflead.rates import routes as rates
from prooflead.search import routes as search
from prooflead.search.client import SearchClient
from prooflead.search.sentence import Model
from prooflead.search.service import Snapshots
from prooflead.signals import routes as signals
from prooflead.storage import make_storage
from prooflead.views import routes as views

CHECK_TIMEOUT_SECONDS = 2

log = logging.getLogger("prooflead.health")


async def _check_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _check_redis(url: str) -> None:
    async with Redis.from_url(url) as client:
        await client.ping()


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


def create_app(
    settings: Settings, payment_transport: httpx2.AsyncBaseTransport | None = None
) -> FastAPI:
    configure_logging()
    # The health check opens a new connection each time. Requests use a pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    database = Database(settings.database_url)
    storage = make_storage(settings)
    client = None
    if settings.opensearch_url:
        client = SearchClient(settings.opensearch_url, settings.opensearch_prefix, timeout=7)

    model_key = settings.model_key.get_secret_value()
    model_http = httpx2.AsyncClient(trust_env=False) if model_key else None

    providers = Providers(settings, payment_transport)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # A manager can run one time only, so each start makes a new one.
        app.state.mcp = make_manager()
        async with app.state.mcp.run():
            yield
        if client is not None:
            await client.close()
        if model_http is not None:
            await model_http.aclose()
        await providers.close()
        await engine.dispose()
        await database.dispose()

    # No public API documents: only health, brand and webhook routes work without a token.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.database = database
    app.state.storage = storage
    app.state.cipher = settings.cipher()
    app.state.oauth = oauth.make_server(database, app.state.cipher, settings.app_url)
    app.state.search = client
    app.state.snapshots = Snapshots(client) if client else None
    app.state.model_http = model_http
    app.state.providers = providers
    app.state.model = Model(settings.model_url, model_key, settings.model_name)
    # The last middleware runs first. So each refusal gets a request ID and a log line.
    app.add_middleware(TokenMiddleware, key=load_public_key(settings.token_public_key))
    app.add_middleware(RequestMiddleware)
    add_error_handlers(app)
    app.include_router(views.router)
    app.include_router(brand.public_router)
    app.include_router(brand.admin_router)
    app.include_router(fields.router)
    app.include_router(rates.router)
    app.include_router(plans.router)
    app.include_router(credits.router)
    app.include_router(delivery.router)
    app.include_router(control.router)
    app.include_router(opt_out.router)
    app.include_router(exports.router)
    app.include_router(payments.router)
    app.include_router(bounces.router)
    app.include_router(imports.router)
    app.include_router(search.router)
    app.include_router(audit_routes.router)
    app.include_router(panel.router)
    app.include_router(companies.router)
    app.include_router(signals.router)
    app.include_router(list_audits.router)
    app.include_router(api.key_router)
    app.include_router(api.connection_router)
    app.include_router(api.router)
    app.include_router(api.document_router)
    app.router.routes.append(Route("/mcp", api.McpDoor()))
    if app.state.oauth is not None:
        app.router.routes.extend(app.state.oauth.routes())

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        probes = {
            "database": _check_database(engine),
            "redis": _check_redis(settings.redis_url),
            "storage": storage.check(),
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
