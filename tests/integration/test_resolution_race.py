"""Coordinate independent HTTP requests and observe actual PostgreSQL lock waits."""

import asyncio
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from httpx import Response
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.db.inventory import Seat, User
from slotguard.db.reservations import Reservation
from slotguard.repositories import reservations

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services, pytest.mark.concurrency]


async def wait_for_blocked_writer(blocker: AsyncSession) -> None:
    blocked = text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_locks
            WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
        )
    """)
    while not await blocker.scalar(blocked):
        await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("first", "second"), [("confirm", "cancel"), ("cancel", "confirm")]
)
@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
async def test_command_order(
    catalog: Catalog,
    held: str,
    first: str,
    second: str,
    rollback: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pause the first request after the real UPDATE. Let the next request
    # proceed only once PostgreSQL shows a wait on the first backend.
    written = asyncio.Event()
    original = reservations.finish
    c = catalog.case
    url = f"reservations/{held}/"
    states = {"confirm": "CONFIRMED", "cancel": "CANCELLED"}

    async def observed(db: AsyncSession, row: Reservation, status: str) -> Reservation:
        updated = await original(db, row, status)
        if status == states[first]:
            written.set()
            await wait_for_blocked_writer(db)
            if rollback:
                raise RuntimeError("forced rollback")
        return updated

    monkeypatch.setattr(reservations, "finish", observed)

    async def initial() -> Response | None:
        if not rollback:
            return await c.client.post(url + first, headers=catalog.headers)
        with pytest.raises(RuntimeError, match="forced rollback"):
            await c.client.post(url + first, headers=catalog.headers)
        return None

    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        leader = tasks.create_task(initial())
        await written.wait()
        follower = await c.client.post(url + second, headers=catalog.headers)
    if rollback:
        assert leader.result() is None
        winner = follower
        expected = states[second]
    else:
        assert (
            follower.status_code == 409
            and follower.json()["code"] == "reservation_resolved"
        )
        winner = leader.result()
        expected = states[first]
    assert winner is not None and winner.status_code == 200
    assert winner.json()["status"] == expected
    async with c.sessions() as db:
        row = await db.get(Reservation, UUID(held))
        assert row.status == expected and row.resolved_at == datetime.fromisoformat(
            winner.json()["resolved_at"]
        )


@pytest.mark.parametrize("command", ["confirm", "cancel"])
async def test_repeated_command_changes_one_row_once(
    catalog: Catalog, held: str, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    real = reservations.finish

    async def counted(db: AsyncSession, row: Reservation, status: str) -> Reservation:
        nonlocal calls
        calls += 1
        return await real(db, row, status)

    monkeypatch.setattr(reservations, "finish", counted)
    gate = asyncio.Barrier(8)

    async def send() -> Response:
        await gate.wait()
        return await catalog.case.client.post(
            f"reservations/{held}/{command}", headers=catalog.headers
        )

    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        requests = [tasks.create_task(send()) for _ in range(8)]
    replies = [job.result() for job in requests]
    assert calls == 1
    assert all(r.status_code == 200 and r.json() == replies[0].json() for r in replies)
    async with catalog.case.sessions() as db:
        row = await db.get(Reservation, UUID(held))
        assert row.resolved_at == datetime.fromisoformat(
            replies[0].json()["resolved_at"]
        )


async def test_deadline_passes_during_wait(
    catalog: Catalog, target: dict[str, str]
) -> None:
    c = catalog.case
    seat_id = UUID(target["seat_id"])
    async with (
        asyncio.timeout(10),
        asyncio.TaskGroup() as tasks,
        c.sessions.begin() as blocker,
    ):
        # Warm the second connection before the short, deliberate wait.
        async with c.sessions() as reader:
            owner = await reader.scalar(select(User.id).where(User.email == c.email))
            row = Reservation(
                seat_id=seat_id,
                user_id=owner,
                expires_at=func.clock_timestamp() + timedelta(seconds=1),
            )
            reader.add(row)
            await reader.commit()
            await reader.refresh(row)
        await blocker.get(Seat, seat_id, with_for_update=True)
        task = tasks.create_task(
            c.client.post(f"reservations/{row.id}/confirm", headers=catalog.headers)
        )
        await wait_for_blocked_writer(blocker)
        assert await blocker.scalar(select(func.clock_timestamp())) < row.expires_at
        while await blocker.scalar(select(func.clock_timestamp())) < row.expires_at:
            await asyncio.sleep(0.02)
        assert not task.done()
    result = task.result()
    assert result.status_code == 409 and result.json()["code"] == "hold_expired"
    async with c.sessions() as db:
        assert (await db.get(Reservation, row.id)).status == "EXPIRED"
