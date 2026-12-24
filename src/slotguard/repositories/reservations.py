"""PostgreSQL primitives for single-seat reservation transactions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Event, Seat
from slotguard.db.reservations import Reservation


async def lock_event(db: AsyncSession, event_id: UUID) -> datetime | None:
    return await db.scalar(
        select(Event.starts_at).where(Event.id == event_id).with_for_update(read=True)
    )


async def lock_seat(db: AsyncSession, event_id: UUID, seat_id: UUID) -> bool | None:
    # Even a never-booked seat has a row to lock.
    return await db.scalar(
        select(Seat.is_enabled)
        .where(Seat.event_id == event_id, Seat.id == seat_id)
        .with_for_update()
    )


async def expire_due(db: AsyncSession, seat_id: UUID, now: datetime) -> None:
    await db.execute(
        update(Reservation)
        .where(
            Reservation.seat_id == seat_id,
            Reservation.status == "HELD",
            Reservation.expires_at <= now,
        )
        .values(status="EXPIRED")
    )


async def claim(
    db: AsyncSession,
    seat_id: UUID,
    user_id: UUID,
    held_at: datetime,
    expires_at: datetime,
) -> Reservation | None:
    # Match only the partial unique index. Other integrity errors must surface.
    stmt = (
        insert(Reservation)
        .values(
            seat_id=seat_id, user_id=user_id, held_at=held_at, expires_at=expires_at
        )
        .on_conflict_do_nothing(
            index_elements=[Reservation.seat_id],
            index_where=text("status IN ('HELD', 'CONFIRMED')"),
        )
        .returning(Reservation)
    )
    return await db.scalar(stmt)


async def owned(
    db: AsyncSession, reservation_id: UUID, user_id: UUID
) -> Reservation | None:
    return await db.scalar(
        select(Reservation).where(
            Reservation.id == reservation_id, Reservation.user_id == user_id
        )
    )
