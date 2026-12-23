"""Observe a real PostgreSQL wait before deciding the first writer's outcome."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slotguard.core.config import Settings
from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation
from slotguard.db.session import open_resources

from .fixtures_db import account, add_seat

pytestmark = [pytest.mark.integration, pytest.mark.services, pytest.mark.concurrency]


@dataclass(frozen=True)
class Race:
    sessions: async_sessionmaker[AsyncSession]
    seat_id: UUID
    first: UUID
    second: UUID


@pytest.fixture
async def race() -> AsyncIterator[Race]:
    # Both connections must see the parents. Commit only synthetic, random IDs.
    settings = Settings(db_pool_size=2, db_max_overflow=0)
    if settings.environment == "production" or settings.db_host not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        pytest.fail("Run the seat race on a local development database only")
    async with open_resources(settings) as resources:
        sessions = resources.sessions
        async with sessions.begin() as setup:
            alice, bob = account(), account()
            setup.add_all([alice, bob])
            seat = await add_seat(setup)
        try:
            yield Race(sessions, seat.id, alice.id, bob.id)
        finally:
            async with sessions.begin() as cleanup:
                await cleanup.execute(
                    delete(Reservation).where(Reservation.seat_id == seat.id)
                )
                await cleanup.execute(delete(Seat).where(Seat.id == seat.id))
                await cleanup.execute(delete(Event).where(Event.id == seat.event_id))
                await cleanup.execute(
                    delete(User).where(User.id.in_([alice.id, bob.id]))
                )


def hold(seat_id: UUID, owner: UUID) -> Reservation:
    return Reservation(
        seat_id=seat_id,
        user_id=owner,
        expires_at=func.clock_timestamp() + text("interval '5 minutes'"),
    )


async def attempt_commit(session: AsyncSession) -> str:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if exc.orig.sqlstate != "23505" or "uq_reservations_active_seat" not in str(
            exc.orig
        ):
            raise
        return "conflict"
    return "committed"


@pytest.mark.parametrize("commit_first", [True, False], ids=["commit", "rollback"])
async def test_waiting_writer(race: Race, commit_first: bool) -> None:
    async with (
        asyncio.timeout(15),
        race.sessions() as first,
        race.sessions() as second,
        asyncio.TaskGroup() as writers,
    ):
        first.add(hold(race.seat_id, race.first))
        await first.flush()
        pid = await second.scalar(select(func.pg_backend_pid()))
        second.add(hold(race.seat_id, race.second))
        waiting = writers.create_task(attempt_commit(second))

        # Never infer lock contention from task timing or a fixed sleep.
        blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
        while not await first.scalar(blocked, {"pid": pid}):
            assert not waiting.done(), "Second writer finished without blocking"
            await asyncio.sleep(0.01)

        if commit_first:
            await first.commit()
            assert await waiting == "conflict"
        else:
            await first.rollback()
            assert await waiting == "committed"

    async with race.sessions() as observer:
        rows = await observer.execute(
            select(Reservation.user_id, Reservation.status).where(
                Reservation.seat_id == race.seat_id
            )
        )
        expected = race.first if commit_first else race.second
        assert rows.all() == [(expected, "HELD")]


@pytest.mark.parametrize(
    "hold_first", [True, False], ids=["hold-first", "disable-first"]
)
async def test_hold_and_disable_cannot_both_commit(
    race: Race, hold_first: bool
) -> None:
    async def attempt(session: AsyncSession) -> None:
        with pytest.raises(IntegrityError, match="fk_reservations_seat_enabled"):
            await session.commit()
        await session.rollback()

    async with (
        asyncio.timeout(15),
        race.sessions() as first,
        race.sessions() as second,
        asyncio.TaskGroup() as writers,
    ):
        reserver, admin = (first, second) if hold_first else (second, first)
        pid = await second.scalar(select(func.pg_backend_pid()))
        seat = await admin.get(Seat, race.seat_id)
        assert seat
        seat.is_enabled = False
        reserver.add(hold(race.seat_id, race.first))
        await first.flush()
        waiting = writers.create_task(attempt(second))
        blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
        while not await first.scalar(blocked, {"pid": pid}):
            assert not waiting.done(), "Expected a foreign-key wait"
            await asyncio.sleep(0.01)
        await first.commit()
        await waiting

    async with race.sessions() as observer:
        current = await observer.get(Seat, race.seat_id)
        assert current and current.is_enabled is hold_first
        rows = await observer.scalars(
            select(Reservation.status).where(Reservation.seat_id == race.seat_id)
        )
        assert rows.all() == (["HELD"] if hold_first else [])
