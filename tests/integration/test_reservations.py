"""Test the schema directly, including writes that bypass future API checks."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.reservations import Reservation

from .fixtures_db import account, add_seat

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def new_claim(db: AsyncSession, *, overdue: bool = False) -> Reservation:
    user = account()
    db.add(user)
    seat = await add_seat(db)
    now = func.clock_timestamp()
    return Reservation(
        seat_id=seat.id,
        user_id=user.id,
        held_at=now - text("interval '10 minutes'"),
        expires_at=now
        + text("interval '-1 minute'" if overdue else "interval '5 minutes'"),
    )


@pytest.mark.parametrize("status", ["HELD", "CONFIRMED"])
async def test_active_claim_blocks_another(db: AsyncSession, status: str) -> None:
    first = await new_claim(db)
    db.add(first)
    await db.flush()
    await db.refresh(first)
    assert first.status == "HELD" and first.resolved_at is None
    if status == "CONFIRMED":
        first.status = status
        await db.flush()
        await db.refresh(first)
        assert first.resolved_at is not None
    db.add(
        Reservation(
            user_id=first.user_id, seat_id=first.seat_id, expires_at=first.expires_at
        )
    )
    with pytest.raises(IntegrityError, match="uq_reservations_active_seat"):
        await db.flush()


@pytest.mark.parametrize("status", ["CANCELLED", "EXPIRED"])
async def test_reuse_keeps_history(db: AsyncSession, status: str) -> None:
    first = await new_claim(db, overdue=status == "EXPIRED")
    db.add(first)
    await db.flush()
    first.status = status
    await db.flush()
    second = Reservation(
        user_id=first.user_id,
        seat_id=first.seat_id,
        expires_at=func.clock_timestamp() + text("interval '5 minutes'"),
    )
    db.add(second)
    await db.flush()
    states = await db.scalars(
        select(Reservation.status).where(Reservation.seat_id == first.seat_id)
    )
    assert sorted(states) == sorted([status, "HELD"])


@pytest.mark.parametrize(
    "field,expected",
    [
        ("seat_id", "fk_reservations_seat"),
        ("user_id", "fk_reservations_user"),
        ("status", "invalid initial hold"),
        ("expires_at", "ck_reservations_deadline"),
        ("resolved_at", "ck_reservations_resolution"),
    ],
)
async def test_invalid_insert(db: AsyncSession, field: str, expected: str) -> None:
    claim = await new_claim(db)
    values = {
        "seat_id": uuid4(),
        "user_id": uuid4(),
        "status": "CONFIRMED",
        "expires_at": func.now() - text("interval '1 hour'"),
        "resolved_at": func.now(),
    }
    setattr(claim, field, values[field])
    db.add(claim)
    with pytest.raises(IntegrityError, match=expected):
        await db.flush()


@pytest.mark.parametrize("status", ["CONFIRMED", "CANCELLED", "EXPIRED"])
async def test_deadline_fence(db: AsyncSession, status: str) -> None:
    claim = await new_claim(db, overdue=status != "EXPIRED")
    db.add(claim)
    await db.flush()
    claim.status = status
    with pytest.raises(IntegrityError, match="hold deadline conflict"):
        await db.flush()


async def test_no_owner_transfer(db: AsyncSession) -> None:
    claim = await new_claim(db)
    db.add(claim)
    await db.flush()
    claim.user_id = uuid4()
    with pytest.raises(IntegrityError, match="immutable hold fields"):
        await db.flush()


@pytest.mark.parametrize("status", ["CONFIRMED", "CANCELLED", "EXPIRED"])
async def test_terminal_cannot_reopen(db: AsyncSession, status: str) -> None:
    claim = await new_claim(db, overdue=status == "EXPIRED")
    db.add(claim)
    await db.flush()
    claim.status = status
    await db.flush()
    claim.status = "HELD"
    with pytest.raises(IntegrityError, match="invalid hold transition"):
        await db.flush()


async def test_overdue_hold_blocks_until_explicit_expiration(db: AsyncSession) -> None:
    claim = await new_claim(db, overdue=True)
    db.add(claim)
    await db.flush()
    db.add(
        Reservation(
            user_id=claim.user_id,
            seat_id=claim.seat_id,
            expires_at=func.clock_timestamp() + text("interval '5 minutes'"),
        )
    )
    with pytest.raises(IntegrityError, match="uq_reservations_active_seat"):
        await db.flush()
