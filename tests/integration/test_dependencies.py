"""Exercise the actual database driver and Redis client using the development stack."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.config import Settings
from slotguard.db.session import get_session, open_resources
from slotguard.main import create_app

pytestmark = [pytest.mark.integration, pytest.mark.services]


@asynccontextmanager
async def dependency_client(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings)

    @app.get("/test/session")
    async def probe(session: Annotated[AsyncSession, Depends(get_session)]) -> int:
        return await session.scalar(text("SELECT 1"))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


async def test_ready_and_request_session() -> None:
    async with dependency_client(Settings(environment="testing")) as client:
        result = await client.get("/health/ready")
        assert result.status_code == 200
        assert result.json() == {
            "status": "ready",
            "database": "connected",
            "redis": "connected",
        }
        assert result.headers["cache-control"] == "no-store"
        assert (await client.get("/test/session")).json() == 1


@pytest.mark.parametrize(
    ("db_down", "redis_down", "code", "state"),
    [
        (False, True, 200, "degraded"),
        (True, False, 503, "unavailable"),
        (True, True, 503, "unavailable"),
    ],
)
async def test_dependency_failures(
    db_down: bool, redis_down: bool, code: int, state: str, unused_tcp_port: int
) -> None:
    settings = Settings(environment="testing", probe_timeout=1)
    if db_down:
        settings.db_host, settings.db_port = "127.0.0.1", unused_tcp_port
    if redis_down:
        settings.redis_host, settings.redis_port = "127.0.0.1", unused_tcp_port
    async with dependency_client(settings) as client:
        result = await client.get("/health/ready")
        assert result.status_code == code
        assert result.json() == {
            "status": state,
            "database": "unavailable" if db_down else "connected",
            "redis": "unavailable" if redis_down else "connected",
        }
        assert (await client.get("/health/live")).status_code == 200


async def test_failed_transaction_rolls_back_and_pool_recovers() -> None:
    settings = Settings(environment="testing", db_pool_size=1, db_max_overflow=0)
    async with open_resources(settings) as resources:
        async with resources.sessions.begin() as session:
            await session.execute(text("CREATE TEMP TABLE rollback_probe (n int)"))
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
        with pytest.raises(RuntimeError, match="abort"):
            async with resources.sessions.begin() as session:
                await session.execute(text("INSERT INTO rollback_probe VALUES (1)"))
                assert (
                    await session.scalar(text("SELECT count(*) FROM rollback_probe"))
                    == 1
                )
                raise RuntimeError("abort")
        async with resources.sessions.begin() as session:
            assert await session.scalar(text("SELECT pg_backend_pid()")) == pid
            assert (
                await session.scalar(text("SELECT count(*) FROM rollback_probe")) == 0
            )
