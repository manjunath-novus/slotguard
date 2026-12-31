"""FastAPI application factory for SlotGuard."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

from slotguard.api.admin import router as admin_router
from slotguard.api.auth import router as auth_router
from slotguard.api.events import router as events_router
from slotguard.api.health import router as health_router
from slotguard.api.reservations import router as reservations_router
from slotguard.api.seats import router as seats_router
from slotguard.cache.availability import AvailabilityCache
from slotguard.core.config import Settings, get_settings
from slotguard.core.errors import install_handlers
from slotguard.core.logging import configure_logging
from slotguard.core.metrics import HttpMetrics, HttpMetricsMiddleware
from slotguard.core.passwords import Passwords
from slotguard.db.session import open_resources
from slotguard.services.rate_limit import HoldLimiter

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a SlotGuard application instance."""

    if settings is None:
        settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Manage application startup and shutdown."""

        configure_logging(settings)

        logger.info(
            "Starting %s in %s environment",
            app.title,
            settings.environment,
        )

        try:
            async with open_resources(settings) as resources:
                app.state.resources = resources
                app.state.hold_limiter = HoldLimiter(resources.cache, settings)
                app.state.availability = AvailabilityCache(resources.cache, settings)
                app.state.passwords = Passwords()
                app.state.session_ttl_seconds = settings.session_ttl_seconds
                app.state.hold_ttl_seconds = settings.hold_ttl_seconds
                app.state.idempotency_ttl_seconds = settings.idempotency_ttl_seconds
                yield
        finally:
            logger.info("Shutting down %s", app.title)

    app = FastAPI(
        title=settings.app_name,
        description=(
            "High-concurrency reservation engine for managing "
            "limited inventory through transactional reservations "
            "and database-enforced consistency."
        ),
        version=version("slotguard"),
        debug=settings.debug,
        lifespan=lifespan,
    )

    metrics = HttpMetrics()
    app.state.http_metrics = metrics
    app.add_middleware(HttpMetricsMiddleware, metrics=metrics)

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint() -> Response:
        return Response(
            content=generate_latest(metrics.registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    app.include_router(health_router)
    install_handlers(app)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(admin_router, prefix=settings.api_v1_prefix)
    app.include_router(events_router, prefix=settings.api_v1_prefix)
    app.include_router(seats_router, prefix=settings.api_v1_prefix)
    app.include_router(reservations_router, prefix=settings.api_v1_prefix)

    @app.get("/", include_in_schema=False)
    async def browser_home() -> RedirectResponse:
        return RedirectResponse(url="/app/")

    @app.get("/app/config.json", include_in_schema=False)
    async def browser_config() -> dict[str, str]:
        return {"apiPrefix": settings.api_v1_prefix}

    app.mount(
        "/app",
        StaticFiles(directory=Path(__file__).with_name("web"), html=True),
        name="web",
    )

    return app
