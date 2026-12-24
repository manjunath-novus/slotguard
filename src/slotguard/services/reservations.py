"""Serialize competing holds per seat, without locking an entire concert."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.errors import AppError
from slotguard.repositories import access, reservations
from slotguard.schemas.reservations import HoldRequest, ReservationView
from slotguard.services.access import token_digest, unauthorized


async def hold(
    db: AsyncSession, token: str, data: HoldRequest, ttl: int
) -> ReservationView:
    digest = token_digest(token)
    try:
        async with db.begin():
            await db.execute(text("SET LOCAL lock_timeout = '2s'"))
            session = await access.lock_session(db, digest)
            if session is None:
                raise unauthorized()
            user_id, session_end = session
            start = await reservations.lock_event(db, data.event_id)
            if start is None:
                raise AppError(404, "event_not_found", "Event not found.")
            enabled = await reservations.lock_seat(db, data.event_id, data.seat_id)
            if enabled is None:
                raise AppError(
                    404, "seat_not_found", "Seat not found for this concert."
                )

            # now() is fixed at transaction start. Sample the actual time after waiting.
            now: datetime = (
                await db.execute(text("SELECT clock_timestamp()"))
            ).scalar_one()
            if now >= session_end:
                raise unauthorized()
            if now >= start:
                raise AppError(409, "event_started", "The concert has started.")
            if not enabled:
                raise AppError(409, "seat_disabled", "The seat is disabled.")
            await reservations.expire_due(db, data.seat_id, now)
            row = await reservations.claim(
                db, data.seat_id, user_id, now, min(now + timedelta(seconds=ttl), start)
            )
            if row is None:
                raise AppError(
                    409, "seat_taken", "This seat is already held or confirmed."
                )
            return ReservationView.model_validate(row)
    except (DBAPIError, PoolTimeout) as exc:
        # The transaction context has rolled back. Do not mask unknown DB failures.
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) not in {
            "55P03",
            "40P01",
            "40001",
        }:
            raise
        raise AppError(
            503, "reservation_busy", "Contention prevented the hold. Try again later."
        ) from exc


async def detail(db: AsyncSession, token: str, reservation_id: UUID) -> ReservationView:
    async with db.begin():
        user = await access.owner(db, token_digest(token))
        if user is None:
            raise unauthorized()
        row = await reservations.owned(db, reservation_id, user.id)
        if row is None:
            raise AppError(404, "reservation_not_found", "Reservation not found.")
        return ReservationView.model_validate(row)
