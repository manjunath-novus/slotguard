"""An atomic Redis budget per authenticated account for hold requests."""

import asyncio
import logging
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.config import Settings
from slotguard.core.errors import AppError
from slotguard.services.access import authenticate

logger = logging.getLogger(__name__)

# One window starts on the first admission. Denials never extend its TTL.
# Return 0 when accepted, otherwise the remaining wait in milliseconds.
_ADMIT = """
local used = tonumber(redis.call('GET', KEYS[1]) or '0')
local remaining = redis.call('PTTL', KEYS[1])
if remaining < 0 then
    redis.call('SET', KEYS[1], 1, 'PX', ARGV[2])
    return 0
end
if used >= tonumber(ARGV[1]) then
    return math.max(1, remaining)
end
redis.call('INCR', KEYS[1])
return 0
"""


class HoldLimiter:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.limit = settings.hold_rate_limit
        self.window_ms = settings.hold_rate_window_seconds * 1000
        self.timeout = settings.redis_operation_timeout_ms / 1000
        self.prefix = (
            f"slotguard:{settings.environment}:{settings.db_name}:hold-limit:v1"
        )

    def key(self, owner: UUID) -> str:
        return f"{self.prefix}:{owner}"

    async def admit(self, owner: UUID) -> None:
        """Reject an exhausted budget. Redis failures leave PostgreSQL in charge."""
        if not self.limit:
            return
        try:
            async with asyncio.timeout(self.timeout):
                wait = int(
                    await self.redis.eval(
                        _ADMIT, 1, self.key(owner), self.limit, self.window_ms
                    )
                )
        except (RedisError, TimeoutError, UnicodeError) as exc:
            logger.warning("Hold rate limit bypassed (%s)", type(exc).__name__)
            return
        if wait > 0:
            raise AppError(
                429,
                "hold_rate_limited",
                "Too many hold attempts. Retry after the indicated delay.",
                retry_after=(wait + 999) // 1000,
            )

    async def check(self, db: AsyncSession, token: str) -> None:
        if not self.limit:
            return
        # End the identity read before Redis. The existing write transaction
        # still locks and revalidates the session, including concurrent logout.
        try:
            account = await authenticate(db, token)
        except (PoolTimeout, TimeoutError) as exc:
            reason = (
                "pool_timeout" if isinstance(exc, PoolTimeout) else "connect_timeout"
            )
            logger.warning("Hold admission database timeout (%s)", reason)
            raise AppError(
                503, "reservation_busy", "Database busy. Try again later."
            ) from exc
        await self.admit(account.id)
