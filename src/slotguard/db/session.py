"""Own one bounded connection pool per application process."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from fastapi import Request
from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from slotguard.core.config import Settings


def database_url(settings: Settings) -> URL:
    return URL.create(
        "postgresql+asyncpg",
        username=settings.db_user,
        password=settings.db_password.get_secret_value()
        if settings.db_password
        else None,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )


@dataclass(frozen=True, slots=True)
class Resources:
    sessions: async_sessionmaker[AsyncSession]
    cache: Redis
    timeout: float


@asynccontextmanager
async def open_resources(settings: Settings) -> AsyncIterator[Resources]:
    """Create clients lazily so liveness works even during a dependency outage."""
    async with AsyncExitStack() as stack:
        engine = create_async_engine(
            database_url(settings),
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
            pool_timeout=settings.db_pool_timeout_seconds,
            connect_args={"timeout": settings.db_connect_timeout_seconds},
            hide_parameters=True,
        )
        stack.push_async_callback(engine.dispose)
        # Wait briefly for a free connection during bursts. An immediate
        # pool error would silently bypass the limiter under normal contention.
        pool = BlockingConnectionPool(
            timeout=settings.probe_timeout,
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password.get_secret_value()
            if settings.redis_password
            else None,
            socket_connect_timeout=settings.probe_timeout,
            socket_timeout=settings.probe_timeout,
            max_connections=10,
            # A lost reply may follow an applied write. Never retry it implicitly.
            retry=Retry(NoBackoff(), 0),
            decode_responses=True,
        )
        cache = Redis.from_pool(pool)
        stack.push_async_callback(cache.aclose)
        yield Resources(
            async_sessionmaker(engine, expire_on_commit=False),
            cache,
            settings.probe_timeout,
        )


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a request-local session. Services own the transaction and commit."""
    resources: Resources = request.app.state.resources
    async with resources.sessions() as session:
        yield session
