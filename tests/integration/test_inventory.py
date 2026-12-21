"""Validate constraints in PostgreSQL, independent of API validation."""

from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Event, Seat

from .fixtures_db import account, add_seat

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def test_database_defaults(db: AsyncSession) -> None:
    user = account()
    db.add(user)
    seat = await add_seat(db)
    assert seat.id and seat.is_enabled
    assert user.id and user.role == "USER"
    assert user.created_at.tzinfo is not None


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("email", "User@example.invalid", "ck_users_email_canonical"),
        ("email", "a b@example.invalid", "ck_users_email_canonical"),
        ("password_hash", " ", "ck_users_hash"),
        ("role", "ROOT", "ck_users_role"),
    ],
)
async def test_reject_invalid_account(
    db: AsyncSession, field: str, value: str, constraint: str
) -> None:
    user = account()
    setattr(user, field, value)
    db.add(user)
    with pytest.raises(IntegrityError, match=constraint):
        await db.flush()


async def test_email_unique(db: AsyncSession) -> None:
    first, second = account(), account()
    second.email = first.email
    db.add_all([first, second])
    with pytest.raises(IntegrityError, match="uq_users_email"):
        await db.flush()


async def test_label_scope(db: AsyncSession) -> None:
    left = await add_seat(db)
    right = await add_seat(db)
    assert left.event_id != right.event_id and left.label == right.label
    db.add(Seat(event_id=left.event_id, label=left.label))
    with pytest.raises(IntegrityError, match="uq_seats_event_label"):
        await db.flush()


@pytest.mark.parametrize("label", ["", "a-01", " A-01", "A--01"])
async def test_label_format(db: AsyncSession, label: str) -> None:
    seat = await add_seat(db)
    seat.label = label
    with pytest.raises(IntegrityError, match="ck_seats_label"):
        await db.flush()


async def test_unknown_event(db: AsyncSession) -> None:
    db.add(Seat(event_id=uuid4(), label="A1"))
    with pytest.raises(IntegrityError, match="fk_seats_event"):
        await db.flush()


async def test_event_delete_cannot_orphan_seats(db: AsyncSession) -> None:
    seat = await add_seat(db)
    with pytest.raises(IntegrityError, match="fk_seats_event"):
        await db.execute(delete(Event).where(Event.id == seat.event_id))
