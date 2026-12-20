"""Probe dependencies concurrently without leaking connection errors to HTTP clients."""

import asyncio
import logging
from collections.abc import Awaitable

from sqlalchemy import text

from slotguard.db.session import Resources

logger = logging.getLogger(__name__)


async def _database(resources: Resources) -> bool:
    async with resources.sessions() as session:
        return bool(await session.scalar(text("SELECT 1")))


async def _redis(resources: Resources) -> bool:
    return bool(await resources.cache.ping())


async def _probe(name: str, operation: Awaitable[bool], timeout: float) -> bool:
    try:
        async with asyncio.timeout(timeout):
            return await operation
    except Exception as exc:
        logger.warning("%s readiness failed (%s)", name, type(exc).__name__)
        return False


async def check_dependencies(resources: Resources) -> tuple[bool, bool]:
    postgres, redis = await asyncio.gather(
        _probe("postgres", _database(resources), resources.timeout),
        _probe("redis", _redis(resources), resources.timeout),
    )
    return postgres, redis
