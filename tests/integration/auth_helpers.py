"""Use synthetic accounts on the local Compose database only."""

import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.config import Settings
from slotguard.db.inventory import User
from slotguard.main import create_app
from slotguard.services.rate_limit import HoldLimiter


@dataclass
class AuthCase:
    client: AsyncClient
    sessions: async_sessionmaker[AsyncSession]
    email: str
    password: str
    cache: AvailabilityCache
    limiter: HoldLimiter

    @property
    def credentials(self) -> dict[str, str]:
        return {"email": self.email, "password": self.password}


@pytest.fixture
async def auth_case() -> AsyncIterator[AuthCase]:
    settings = Settings(api_v1_prefix="/test/v1")
    if settings.environment == "production" or settings.db_host not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        pytest.fail("Use a local development database for authentication tests")
    email = f"sg-{uuid4().hex}@example.com"
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/test/v1/"
        ) as client,
    ):
        sessions = app.state.resources.sessions
        try:
            yield AuthCase(
                client,
                sessions,
                email,
                secrets.token_urlsafe(24),
                app.state.availability,
                app.state.hold_limiter,
            )
        finally:
            async with sessions.begin() as db:
                await db.execute(delete(User).where(User.email == email))
