"""Demonstrate lock scope and atomic reclamation using independent sessions."""

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select, text

from slotguard.db.inventory import Seat, User
from slotguard.db.reservations import Reservation
from slotguard.repositories import reservations

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services, pytest.mark.concurrency]


async def two_seats(catalog: Catalog) -> tuple[str, str, str]:
    event = await catalog.create()
    response = await catalog.case.client.post(
        f"admin/events/{event}/seats",
        headers=catalog.headers,
        json={"labels": ["A", "B"]},
    )
    assert response.status_code == 201
    a, b = response.json()["items"]
    await catalog.role("USER")
    return event, a["id"], b["id"]


@pytest.mark.parametrize("claim_first", [False, True], ids=["free", "claimed"])
async def test_waiter_locks_only_its_seat(
    catalog: Catalog, monkeypatch: pytest.MonkeyPatch, claim_first: bool
) -> None:
    event, first, second = await two_seats(catalog)
    case = catalog.case

    async def reserve(seat: str):
        return await case.client.post(
            "reservations",
            headers=catalog.headers,
            json={"event_id": event, "seat_id": seat},
        )

    # Hold A from a separate connection and observe a real waiter before posting B.
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with case.sessions.begin() as blocker:
            await blocker.get(Seat, UUID(first), with_for_update=True)
            waiting = tasks.create_task(reserve(first))
            blocked = text("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_locks
                    WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                )
            """)
            while not await blocker.scalar(blocked):
                assert not waiting.done(), "Expected the reservation request to wait"
                await asyncio.sleep(0.01)
            assert (await reserve(second)).status_code == 201
            before_release = await blocker.scalar(select(func.clock_timestamp()))
            assert not waiting.done()
            if claim_first:
                owner = await blocker.scalar(
                    select(User.id).where(User.email == case.email)
                )
                blocker.add(
                    Reservation(
                        seat_id=UUID(first),
                        user_id=owner,
                        expires_at=func.clock_timestamp() + timedelta(minutes=5),
                    )
                )

                async def unexpected_insert(*args: object) -> None:
                    raise AssertionError("The waiter missed the committed hold")

                monkeypatch.setattr(reservations, "claim", unexpected_insert)
        result = await waiting
        if claim_first:
            assert result.status_code == 409 and result.json()["code"] == "seat_taken"
            return
        assert result.status_code == 201
    async with case.sessions() as db:
        row = await db.get(Reservation, UUID(result.json()["id"]))
        assert row.held_at >= before_release


async def test_only_one_replacement_after_expiry(catalog: Catalog) -> None:
    event, first, _ = await two_seats(catalog)
    case = catalog.case
    seat = UUID(first)
    async with case.sessions.begin() as db:
        user = await db.scalar(select(User.id).where(User.email == case.email))
        old = Reservation(
            seat_id=seat,
            user_id=user,
            held_at=func.clock_timestamp() - timedelta(minutes=10),
            expires_at=func.clock_timestamp() - timedelta(minutes=5),
        )
        db.add(old)

    gate = asyncio.Barrier(12)

    async def reserve():
        await gate.wait()
        return await case.client.post(
            "reservations",
            headers=catalog.headers,
            json={"event_id": event, "seat_id": first},
        )

    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        requests = [tasks.create_task(reserve()) for _ in range(12)]
    results = [t.result() for t in requests]
    assert sorted(r.status_code for r in results) == [201] + [409] * 11
    assert all(
        r.json()["code"] == "seat_taken" for r in results if r.status_code == 409
    )
    winner = next(r.json()["id"] for r in results if r.status_code == 201)
    async with case.sessions() as db:
        rows = await db.execute(
            select(Reservation.id, Reservation.status)
            .where(Reservation.seat_id == seat)
            .order_by(Reservation.held_at)
        )
        assert rows.all() == [(old.id, "EXPIRED"), (UUID(winner), "HELD")]
