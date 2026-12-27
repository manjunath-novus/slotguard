"""Best-effort caching with a short-lived, single-use publication token."""

import asyncio
import logging
from uuid import UUID, uuid4

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from slotguard.core.config import Settings
from slotguard.schemas.availability import Availability

logger = logging.getLogger(__name__)

# DEL after a commit also removes any pending token. A slow reader can then
# return its own snapshot but cannot overwrite a fresher one in Redis.
_PUBLISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
return 1
"""


class AvailabilityCache:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.ttl = settings.availability_ttl_seconds
        self.timeout = settings.redis_operation_timeout_ms / 1000
        self.prefix = (
            f"slotguard:{settings.environment}:{settings.db_name}:availability:v1"
        )

    def key(self, event_id: UUID) -> str:
        return f"{self.prefix}:{event_id}"

    async def lookup(self, event_id: UUID) -> tuple[Availability | None, str | None]:
        """Return a hit, exclusive permission to fill, or a database-only read."""
        if self.ttl == 0:
            return None, None
        token = "pending:" + uuid4().hex
        try:
            async with asyncio.timeout(self.timeout):
                # Redis 7 SET NX GET returns the previous value on contention.
                # Start the TTL *before* sampling PostgreSQL, never at publication.
                raw = await self.redis.set(
                    self.key(event_id), token, nx=True, get=True, ex=self.ttl
                )
            if raw is None:
                return None, token
            if not isinstance(raw, str) or raw.startswith("pending:"):
                return None, None
            data = Availability.model_validate_json(raw, strict=True)
            if data.event_id == event_id:
                return data, None
        except (RedisError, TimeoutError, UnicodeError, ValidationError) as exc:
            logger.warning("Availability lookup bypassed (%s)", type(exc).__name__)
        return None, None

    async def publish(self, data: Availability, token: str) -> bool:
        try:
            async with asyncio.timeout(self.timeout):
                return bool(
                    await self.redis.eval(
                        _PUBLISH,
                        1,
                        self.key(data.event_id),
                        token,
                        data.model_dump_json(),
                    )
                )
        except (RedisError, TimeoutError, UnicodeError) as exc:
            logger.warning("Availability fill skipped (%s)", type(exc).__name__)
            return False

    async def invalidate(self, event_id: UUID) -> None:
        """Call only after commit. Never turn a successful write into a failure."""
        if self.ttl == 0:
            return
        try:
            async with asyncio.timeout(self.timeout):
                await self.redis.delete(self.key(event_id))
        except (RedisError, TimeoutError, UnicodeError) as exc:
            logger.warning("Availability invalidation failed (%s)", type(exc).__name__)
