"""Event queries ordered to match ix_events_starts_at_id."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Event


async def create(
    db: AsyncSession, title: str, venue: str, starts_at: datetime
) -> Event | None:
    if not await db.scalar(select(func.clock_timestamp() < starts_at)):
        return None
    event = Event(title=title, venue=venue, starts_at=starts_at)
    db.add(event)
    await db.flush()
    return event


async def upcoming(
    db: AsyncSession, limit: int, after: tuple[datetime, UUID] | None
) -> Sequence[Event]:
    query = select(Event).where(Event.starts_at > func.statement_timestamp())
    if after is not None:
        query = query.where(tuple_(Event.starts_at, Event.id) > after)
    rows = await db.scalars(query.order_by(Event.starts_at, Event.id).limit(limit))
    return rows.all()


async def find(db: AsyncSession, event_id: UUID) -> Event | None:
    return await db.get(Event, event_id)
