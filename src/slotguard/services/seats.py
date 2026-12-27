"""Atomic batches, administrative compare-and-swap and public seat maps."""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.errors import AppError
from slotguard.repositories import seats
from slotguard.schemas.seats import (
    CreatedSeats,
    SeatBatch,
    SeatEdit,
    SeatPage,
    SeatRecord,
    SeatView,
)
from slotguard.services.access import admin_write


async def check_event(db: AsyncSession, event_id: UUID, *, lock: bool) -> None:
    available = await seats.event_open(db, event_id, lock=lock)
    if available is None:
        raise AppError(404, "event_not_found", "Event not found.")
    if not available:
        raise AppError(409, "event_started", "The concert has started.")


async def add(
    db: AsyncSession,
    token: str,
    event_id: UUID,
    data: SeatBatch,
    cache: AvailabilityCache,
) -> CreatedSeats:
    async with admin_write(db, token):
        await check_event(db, event_id, lock=True)
        records = await seats.insert_batch(db, event_id, data.labels)
        if len(records) != len(data.labels):
            # Raising before commit rolls back the other labels in this batch.
            raise AppError(
                409, "seat_label_conflict", "One or more seats already exist."
            )
        created = CreatedSeats(
            items=[
                SeatRecord.model_validate(row)
                for row in sorted(records, key=lambda row: row.label)
            ]
        )
    await cache.invalidate(event_id)
    return created


async def edit(
    db: AsyncSession,
    token: str,
    event_id: UUID,
    seat_id: UUID,
    data: SeatEdit,
    cache: AvailabilityCache,
) -> SeatRecord:
    try:
        async with admin_write(db, token):
            await check_event(db, event_id, lock=True)
            seat = await seats.change_enabled(
                db, event_id, seat_id, data.expected_version, data.is_enabled
            )
            if seat is None:
                if not await seats.exists(db, event_id, seat_id):
                    raise AppError(
                        404, "seat_not_found", "Seat not found for this concert."
                    )
                raise AppError(
                    409,
                    "stale_version",
                    "Reload the seat and retry with its current version.",
                )
            edited = SeatRecord.model_validate(seat)
    except IntegrityError as exc:
        error = exc.orig.__cause__ if exc.orig is not None else None
        if getattr(error, "constraint_name", None) == "fk_reservations_seat_enabled":
            raise AppError(
                409, "seat_in_use", "A held or confirmed seat cannot be disabled."
            ) from exc
        raise
    await cache.invalidate(event_id)
    return edited


async def availability(
    db: AsyncSession, event_id: UUID, after: str | None, limit: int
) -> SeatPage:
    async with db.begin():
        await check_event(db, event_id, lock=False)
        rows = await seats.page(db, event_id, after, limit + 1)
        items = []
        for seat, active in rows[:limit]:
            state = active or ("AVAILABLE" if seat.is_enabled else "DISABLED")
            items.append(
                SeatView.model_validate(
                    {
                        "id": seat.id,
                        "label": seat.label,
                        "is_enabled": seat.is_enabled,
                        "version": seat.version,
                        "state": state,
                    }
                )
            )
    return SeatPage(
        items=items, next_after=items[-1].label if len(rows) > limit else None
    )
