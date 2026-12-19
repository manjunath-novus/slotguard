"""Shared test fixtures for the SlotGuard application."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from slotguard.core.config import Settings
from slotguard.main import create_app


@pytest.fixture
def settings() -> Settings:
    """Provide an isolated application configuration for tests."""

    return Settings(
        _env_file=None,
        app_name="SlotGuard",
        environment="testing",
        debug=False,
        log_level="INFO",
        api_v1_prefix="/api/v1",
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """Create a fresh FastAPI application for each test."""

    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Provide an asynchronous HTTP client with application lifespan."""

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)

        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as test_client:
            yield test_client
