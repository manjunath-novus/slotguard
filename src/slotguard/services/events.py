"""Create and browse assigned-seat concerts."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.errors import AppError
from slotguard.repositories import events
from slotguard.schemas.events import EventPage, EventView, NewEvent
from slotguard.services.access import admin_write


async def create(db: AsyncSession, token: str, data: NewEvent) -> EventView:
    async with admin_write(db, token):
        event = await events.create(db, data.title, data.venue, data.starts_at)
        if event is None:
            raise AppError(
                422, "invalid_start", "The concert must start in the future."
            )
        return EventView.model_validate(event)


def parse_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        instant, identifier = cursor.split("~")
        if not instant.endswith("Z"):
            raise ValueError
        return datetime.fromisoformat(instant), UUID(identifier)
    except ValueError as exc:
        raise AppError(
            422, "invalid_cursor", "Use the cursor from the previous page."
        ) from exc


async def upcoming(db: AsyncSession, limit: int, cursor: str | None) -> EventPage:
    after = parse_cursor(cursor) if cursor is not None else None
    async with db.begin():
        rows = await events.upcoming(db, limit + 1, after)
        items = [EventView.model_validate(row) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        stamp = last.starts_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
        next_cursor = f"{stamp}~{last.id}"
    return EventPage(items=items, next_cursor=next_cursor)


async def detail(db: AsyncSession, event_id: UUID) -> EventView:
    async with db.begin():
        event = await events.find(db, event_id)
        if event is None:
            raise AppError(404, "event_not_found", "Event not found.")
        return EventView.model_validate(event)
