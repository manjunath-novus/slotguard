"""PostgreSQL primitives for single-seat reservation transactions."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.idempotency import IdempotencyRecord
from slotguard.db.inventory import Event, Seat
from slotguard.db.reservations import Reservation

ACTIVE_CLAIM = text("""
    SELECT clock_timestamp(), r.status, r.expires_at
    FROM (SELECT CAST(:seat AS uuid) AS id) AS target
    LEFT JOIN reservations AS r
      ON r.seat_id = target.id AND r.status IN ('HELD', 'CONFIRMED')
""")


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


async def active_claim(
    db: AsyncSession, seat_id: UUID
) -> tuple[datetime, str | None, datetime | None]:
    """Read after locking the seat, in a new READ COMMITTED statement."""
    # The one-row target gives us a clock sample even if the seat has no history.
    # Keep the predicate literal so generic plans can use the partial index.
    row = (
        await db.execute(
            ACTIVE_CLAIM,
            {"seat": seat_id},
        )
    ).one()
    return row[0], row[1], row[2]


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


async def begin_idempotency(
    db: AsyncSession,
    user_id: UUID,
    operation: str,
    key: str,
    request_hash: bytes,
    ttl_seconds: int,
) -> tuple[IdempotencyRecord, bool]:
    """Claim a key or lock the prior result; expired keys can be reused."""
    while True:
        statement = (
            insert(IdempotencyRecord)
            .values(
                user_id=user_id,
                operation=operation,
                key=key,
                request_hash=request_hash,
                response_body=None,
                expires_at=text(
                    "clock_timestamp() + (:ttl * interval '1 second')"
                ).bindparams(ttl=ttl_seconds),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    IdempotencyRecord.user_id,
                    IdempotencyRecord.operation,
                    IdempotencyRecord.key,
                ]
            )
            .returning(IdempotencyRecord)
        )
        created = await db.scalar(statement)
        if created is not None:
            return created, True

        existing = await db.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.key == key,
            )
            .with_for_update()
        )
        if existing is None:
            # A cleanup transaction may have deleted the conflicting row.
            # Retry the insert in a fresh READ COMMITTED statement.
            continue

        now = await db.scalar(select(func.clock_timestamp()))
        if now is not None and existing.expires_at <= now:
            renewed = await db.scalar(
                update(IdempotencyRecord)
                .where(
                    IdempotencyRecord.user_id == user_id,
                    IdempotencyRecord.operation == operation,
                    IdempotencyRecord.key == key,
                )
                .values(
                    request_hash=request_hash,
                    response_body=None,
                    created_at=func.clock_timestamp(),
                    expires_at=text(
                        "clock_timestamp() + (:ttl * interval '1 second')"
                    ).bindparams(ttl=ttl_seconds),
                )
                .returning(IdempotencyRecord)
                .execution_options(populate_existing=True)
            )
            if renewed is not None:
                return renewed, True
        return existing, False


async def complete_idempotency(
    db: AsyncSession, record: IdempotencyRecord, response_body: dict[str, Any]
) -> None:
    record.response_body = response_body
    await db.flush()


async def owned(
    db: AsyncSession, reservation_id: UUID, user_id: UUID
) -> Reservation | None:
    return await db.scalar(
        select(Reservation).where(
            Reservation.id == reservation_id, Reservation.user_id == user_id
        )
    )


async def lock_owned(
    db: AsyncSession, reservation_id: UUID, owner: UUID
) -> tuple[Reservation, UUID] | None:
    """Match the hold path's seat-before-reservation lock order.

    Filter by owner before locking. Re-read the reservation in a second
    statement, after any wait on the seat, under READ COMMITTED.
    """
    seat = (
        await db.execute(
            select(Seat.id, Seat.event_id)
            .join(Reservation, Reservation.seat_id == Seat.id)
            .where(Reservation.id == reservation_id, Reservation.user_id == owner)
            .with_for_update(of=Seat)
        )
    ).one_or_none()
    if seat is None:
        return None
    seat_id, event_id = seat
    row = await db.scalar(
        select(Reservation)
        .where(
            Reservation.id == reservation_id,
            Reservation.user_id == owner,
            Reservation.seat_id == seat_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return None if row is None else (row, event_id)


async def finish(db: AsyncSession, row: Reservation, status: str) -> Reservation:
    """Fetch the timestamp set by guard_reservation_transition via RETURNING."""
    statement = (
        update(Reservation)
        .where(
            Reservation.id == row.id,
            Reservation.user_id == row.user_id,
            Reservation.status == "HELD",
        )
        .values(status=status)
        .returning(Reservation)
        .execution_options(populate_existing=True, synchronize_session=False)
    )
    return (await db.scalars(statement)).one()
