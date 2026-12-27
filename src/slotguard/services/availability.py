"""Serve public summaries without a Redis call inside a database transaction."""

from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.errors import AppError
from slotguard.repositories.availability import snapshot
from slotguard.schemas.availability import Availability

CacheResult = Literal["HIT", "MISS", "BYPASS"]


async def summary(
    db: AsyncSession, cache: AvailabilityCache, event_id: UUID
) -> tuple[Availability, CacheResult]:
    data, token = await cache.lookup(event_id)
    if data is not None:
        return data, "HIT"

    async with db.begin():
        row = await snapshot(db, event_id)
    if row is None:
        raise AppError(404, "event_not_found", "Event not found.")
    data, start, deadline = row
    if data.as_of >= start:
        raise AppError(409, "event_started", "The concert has started.")

    # The expiry worker only changes due holds. Bypass the cache near or
    # beyond the earliest deadline so it can remain independent of Redis.
    boundary = min(start, deadline) if deadline is not None else start
    if (
        token is not None
        and data.as_of + timedelta(seconds=cache.ttl) < boundary
        and await cache.publish(data, token)
    ):
        return data, "MISS"
    return data, "BYPASS"
