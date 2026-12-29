"""Serialize competing holds per seat, without locking an entire concert."""

import hashlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.errors import AppError
from slotguard.db.reservations import Reservation
from slotguard.repositories import access, reservations
from slotguard.schemas.reservations import HoldRequest, ReservationView
from slotguard.services.access import token_digest, unauthorized

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _write(db: AsyncSession, token: str) -> AsyncIterator[tuple[UUID, datetime]]:
    """Use the same session lock, timeout and rollback behavior for all writes."""
    digest = token_digest(token)
    try:
        async with db.begin():
            await db.execute(text("SET LOCAL lock_timeout = '2s'"))
            session = await access.lock_session(db, digest)
            if session is None:
                raise unauthorized()
            yield session
    except (DBAPIError, PoolTimeout, TimeoutError) as exc:
        # The transaction context has rolled back. Do not mask unknown DB failures.
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) not in {
            "55P03",
            "40P01",
            "40001",
        }:
            raise
        logger.warning(
            "Reservation contention (%s)",
            getattr(exc.orig, "sqlstate", "unknown")
            if isinstance(exc, DBAPIError)
            else "pool_timeout"
            if isinstance(exc, PoolTimeout)
            else "connect_timeout",
        )
        raise AppError(
            503,
            "reservation_busy",
            "Contention prevented the reservation change. Try again later.",
        ) from exc


async def hold(
    db: AsyncSession,
    token: str,
    data: HoldRequest,
    ttl: int,
    cache: AvailabilityCache,
    idempotency_key: str | None = None,
    idempotency_ttl: int = 86400,
) -> tuple[ReservationView, bool]:
    async with _write(db, token) as (user_id, session_end):
        idempotency_record = None
        if idempotency_key is not None:
            digest = hashlib.sha256(data.model_dump_json().encode("utf-8")).digest()
            idempotency_record, created = await reservations.begin_idempotency(
                db,
                user_id,
                "reservation.hold",
                idempotency_key,
                digest,
                idempotency_ttl,
            )
            if not created:
                # A duplicate can wait for the first writer past session expiry.
                checked_at: datetime = (
                    await db.execute(text("SELECT clock_timestamp()"))
                ).scalar_one()
                if checked_at >= session_end:
                    raise unauthorized()
                if idempotency_record.request_hash != digest:
                    raise AppError(
                        409,
                        "idempotency_key_reused",
                        "This idempotency key was already used for a different request.",
                    )
                if idempotency_record.response_body is None:
                    raise AppError(
                        503,
                        "idempotency_incomplete",
                        "The prior request result is not available. Retry shortly.",
                    )
                result = ReservationView.model_validate(
                    idempotency_record.response_body
                )
                return result, True

        start = await reservations.lock_event(db, data.event_id)
        if start is None:
            raise AppError(404, "event_not_found", "Event not found.")
        enabled = await reservations.lock_seat(db, data.event_id, data.seat_id)
        if enabled is None:
            raise AppError(404, "seat_not_found", "Seat not found for this concert.")

        # now() is fixed at transaction start. Sample the actual time after waiting.
        now, active, deadline = await reservations.active_claim(db, data.seat_id)
        if now >= session_end:
            raise unauthorized()
        if now >= start:
            raise AppError(409, "event_started", "The concert has started.")
        if not enabled:
            raise AppError(409, "seat_disabled", "The seat is disabled.")
        if active is not None:
            if active != "HELD" or deadline is None or deadline > now:
                raise AppError(
                    409, "seat_taken", "This seat is already held or confirmed."
                )
            await reservations.expire_due(db, data.seat_id, now)
        row = await reservations.claim(
            db, data.seat_id, user_id, now, min(now + timedelta(seconds=ttl), start)
        )
        if row is None:
            raise AppError(409, "seat_taken", "This seat is already held or confirmed.")
        result = ReservationView.model_validate(row)
        if idempotency_record is not None:
            await reservations.complete_idempotency(
                db, idempotency_record, result.model_dump(mode="json")
            )
    await cache.invalidate(data.event_id)
    return result, False


async def detail(db: AsyncSession, token: str, reservation_id: UUID) -> ReservationView:
    async with db.begin():
        user = await access.owner(db, token_digest(token))
        if user is None:
            raise unauthorized()
        row = await reservations.owned(db, reservation_id, user.id)
        if row is None:
            raise AppError(404, "reservation_not_found", "Reservation not found.")
        return ReservationView.model_validate(row)


async def _finish_held(
    db: AsyncSession,
    row: Reservation,
    target: Literal["CONFIRMED", "CANCELLED"],
    now: datetime,
) -> Reservation:
    if now >= row.expires_at:
        return await reservations.finish(db, row, "EXPIRED")
    try:
        # The deadline can pass between our time sample and the trigger.
        # Keep the outer locks if the trigger rejects this one statement.
        async with db.begin_nested():
            return await reservations.finish(db, row, target)
    except IntegrityError as exc:
        cause = exc.orig.__cause__ if exc.orig is not None else None
        if (
            getattr(cause, "sqlstate", None) != "23514"
            or getattr(cause, "message", None) != "hold deadline conflict"
        ):
            raise
        return await reservations.finish(db, row, "EXPIRED")


async def resolve(
    db: AsyncSession,
    token: str,
    reservation_id: UUID,
    target: Literal["CONFIRMED", "CANCELLED"],
    cache: AvailabilityCache,
) -> ReservationView:
    async with _write(db, token) as (owner, session_end):
        locked = await reservations.lock_owned(db, reservation_id, owner)
        if locked is None:
            raise AppError(404, "reservation_not_found", "Reservation not found.")
        row, event_id = locked
        now: datetime = (
            await db.execute(text("SELECT clock_timestamp()"))
        ).scalar_one()
        if now >= session_end:
            raise unauthorized()
        changed = row.status == "HELD"
        if changed:
            row = await _finish_held(db, row, target, now)
        result = ReservationView.model_validate(row)

    if changed:
        await cache.invalidate(event_id)
    # Commit EXPIRED before reporting the conflict. Raising inside _write
    # would undo expiration and leave a stale hold in the active-seat index.
    if result.status == "EXPIRED":
        raise AppError(409, "hold_expired", "The hold has expired.")
    if result.status != target:
        raise AppError(
            409,
            "reservation_resolved",
            "The reservation already has a different outcome.",
        )
    return result
