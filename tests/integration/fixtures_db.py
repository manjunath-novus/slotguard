"""Build synthetic, independent rows for database tests."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Event, Seat, User


def account() -> User:
    return User(
        email=f"{uuid4().hex}@example.invalid", password_hash="test-only-placeholder"
    )


def concert() -> Event:
    return Event(
        title="Test concert",
        venue="Hall A",
        starts_at=datetime.now(UTC) + timedelta(days=1),
    )


async def add_seat(session: AsyncSession) -> Seat:
    event = concert()
    session.add(event)
    await session.flush()
    seat = Seat(event_id=event.id, label="A-01")
    session.add(seat)
    await session.flush()
    return seat
