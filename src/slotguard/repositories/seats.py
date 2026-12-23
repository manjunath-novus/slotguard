"""Set-based inventory operations and a version-checked update."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Event, Seat
from slotguard.db.reservations import Reservation


async def event_open(db: AsyncSession, event_id: UUID, *, lock: bool) -> bool | None:
    stmt = select(Event.starts_at > func.statement_timestamp()).where(
        Event.id == event_id
    )
    if lock:
        stmt = stmt.with_for_update(read=True)
    return await db.scalar(stmt)


async def insert_batch(
    db: AsyncSession, event_id: UUID, labels: list[str]
) -> Sequence[Seat]:
    # Consistent key order avoids opposite-order waits on overlapping batches.
    stmt = (
        insert(Seat)
        .values([{"event_id": event_id, "label": label} for label in sorted(labels)])
        .on_conflict_do_nothing(constraint="uq_seats_event_label")
        .returning(Seat)
    )
    return (await db.scalars(stmt)).all()


async def change_enabled(
    db: AsyncSession,
    event_id: UUID,
    seat_id: UUID,
    expected_version: int,
    enabled: bool,
) -> Seat | None:
    stmt = (
        update(Seat)
        .where(
            Seat.event_id == event_id,
            Seat.id == seat_id,
            Seat.version == expected_version,
        )
        .values(is_enabled=enabled, version=Seat.version + 1)
        .returning(Seat)
    )
    return await db.scalar(stmt)


async def exists(db: AsyncSession, event_id: UUID, seat_id: UUID) -> bool:
    return (
        await db.scalar(
            select(Seat.id).where(Seat.event_id == event_id, Seat.id == seat_id)
        )
        is not None
    )


async def page(
    db: AsyncSession, event_id: UUID, after: str | None, limit: int
) -> list[tuple[Seat, str | None]]:
    # The active-seat index guarantees at most one matching reservation per seat.
    query = (
        select(Seat, Reservation.status)
        .outerjoin(
            Reservation,
            and_(
                Reservation.seat_id == Seat.id,
                Reservation.status.in_(("HELD", "CONFIRMED")),
            ),
        )
        .where(Seat.event_id == event_id)
    )
    if after is not None:
        query = query.where(Seat.label > after)
    rows = await db.execute(query.order_by(Seat.label).limit(limit))
    return [(seat, state) for seat, state in rows]
