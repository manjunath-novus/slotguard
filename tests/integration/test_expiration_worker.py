"""Exercise the full cleanup queue in a private, migrated PostgreSQL database."""

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from slotguard.core.config import Settings
from slotguard.db.idempotency import IdempotencyRecord
from slotguard.db.inventory import Seat, User
from slotguard.db.reservations import Reservation
from slotguard.db.session import database_url
from slotguard.repositories.expiration import expire_due_batch
from slotguard.services.expiration import CleanupReport, run_once

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]
ROOT = Path(__file__).resolve().parents[2]
WORKER = (sys.executable, "scripts/expire_holds.py", "--once", "--batch-size", "1")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def worker_database() -> AsyncIterator[str]:
    """The production queries scan all users. Never point them at developer data."""
    settings = Settings()
    if settings.environment == "production" or settings.db_host not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        pytest.fail("Use a local SlotGuard development instance")
    name = "sg_expiry_" + uuid4().hex
    engine = create_async_engine(database_url(settings), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as admin:
            await admin.exec_driver_sql(f'CREATE DATABASE "{name}"')
            try:
                await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, "-m", "alembic", "upgrade", "head"],
                    env={**os.environ, "SLOTGUARD_DB_NAME": name},
                    check=True,
                    cwd=ROOT,
                    timeout=60,
                )
                yield name
            finally:
                await admin.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def use_worker_database(worker_database: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLOTGUARD_DB_NAME", worker_database)
    assert Settings().db_name == worker_database


async def seed(
    catalog: Catalog, target: dict[str, str], offsets: list[int]
) -> list[UUID]:
    """Deadlines are minutes before or after the database clock."""
    async with catalog.case.sessions.begin() as db:
        assert (
            await db.scalar(select(func.current_database()))
            == os.environ["SLOTGUARD_DB_NAME"]
        )
        owner = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        seats = [UUID(target["seat_id"])]
        for i in range(1, len(offsets)):
            seat = Seat(event_id=UUID(target["event_id"]), label=f"B-{i}")
            db.add(seat)
            await db.flush()
            seats.append(seat.id)
        rows = [
            Reservation(
                user_id=owner,
                seat_id=seat_id,
                held_at=func.now() - timedelta(hours=2),
                expires_at=func.now() + timedelta(minutes=minutes),
            )
            for seat_id, minutes in zip(seats, offsets, strict=True)
        ]
        db.add_all(rows)
        await db.flush()
        return [r.id for r in rows]


async def test_expiry_reopens_seat_and_preserves_history(
    catalog: Catalog, target: dict[str, str]
) -> None:
    due, future = await seed(catalog, target, [-5, 60])
    case = catalog.case
    assert await run_once(case.sessions, 10) == CleanupReport(1, 0)
    assert await run_once(case.sessions, 10) == CleanupReport(0, 0)
    async with case.sessions() as db:
        row = await db.get(Reservation, due)
        assert row.status == "EXPIRED" and row.resolved_at >= row.expires_at
        assert (await db.get(Reservation, future)).status == "HELD"
    response = await case.client.post(
        "reservations", headers=catalog.headers, json=target
    )
    assert response.status_code == 201 and response.json()["id"] != str(due)
    async with case.sessions() as db:
        assert (await db.get(Reservation, due)).status == "EXPIRED"


@pytest.mark.concurrency
async def test_two_workers_skip_uncommitted_rows(
    catalog: Catalog, target: dict[str, str]
) -> None:
    ids = await seed(catalog, target, [-30, -20, -10, -5])
    sessions = catalog.case.sessions
    async with asyncio.timeout(10), sessions.begin() as first:
        assert await expire_due_batch(first, 1) == 1
        # The first transaction is still open. A second worker drains the rest.
        assert await run_once(sessions, 1) == CleanupReport(3, 0)
        async with sessions() as observer:
            assert (await observer.get(Reservation, ids[0])).status == "HELD"
    async with sessions() as observer:
        states = await observer.scalars(
            select(Reservation.status).where(Reservation.id.in_(ids))
        )
        assert states.all() == ["EXPIRED"] * 4
    assert await run_once(sessions, 1) == CleanupReport(0, 0)


@pytest.mark.concurrency
async def test_locked_hold_is_revisited(
    catalog: Catalog, target: dict[str, str]
) -> None:
    older, newer = await seed(catalog, target, [-20, -10])
    sessions = catalog.case.sessions
    async with asyncio.timeout(10), sessions.begin() as blocker:
        await blocker.get(Reservation, older, with_for_update=True)
        assert await run_once(sessions, 1) == CleanupReport(1, 0)
        assert (await blocker.get(Reservation, newer)).status == "EXPIRED"
        assert (await blocker.get(Reservation, older)).status == "HELD"
    assert await run_once(sessions, 1) == CleanupReport(1, 0)


async def test_retention_is_independent_of_hold_lifetime(
    catalog: Catalog, target: dict[str, str]
) -> None:
    case = catalog.case
    key = str(uuid4())
    headers = {**catalog.headers, "Idempotency-Key": key}
    original = await case.client.post("reservations", headers=headers, json=target)
    assert original.status_code == 201
    assert await run_once(case.sessions, 1) == CleanupReport(0, 0)
    replay = await case.client.post("reservations", headers=headers, json=target)
    assert replay.headers["Idempotency-Replayed"] == "true"
    async with case.sessions.begin() as db:
        await db.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.key == key)
            .values(
                created_at=func.now() - timedelta(days=2),
                expires_at=func.now() - timedelta(days=1),
            )
        )
    assert await run_once(case.sessions, 1) == CleanupReport(0, 1)
    async with case.sessions() as db:
        assert (
            await db.scalar(
                select(IdempotencyRecord.key).where(IdempotencyRecord.key == key)
            )
            is None
        )
        assert (await db.get(Reservation, UUID(original.json()["id"]))).status == "HELD"


@pytest.mark.concurrency
async def test_worker_process_restart_before_commit(
    catalog: Catalog, target: dict[str, str]
) -> None:
    """Pause the real CLI after its UPDATE, terminate it, then restart it."""
    (rid,) = await seed(catalog, target, [-10])
    sessions = catalog.case.sessions
    async with sessions.begin() as blocker:
        # The worker updates the reservation, then needs the key table before commit.
        await blocker.execute(
            text("LOCK TABLE idempotency_keys IN ACCESS EXCLUSIVE MODE")
        )
        child = await asyncio.create_subprocess_exec(*WORKER, cwd=ROOT)
        try:
            async with asyncio.timeout(20):
                while not await blocker.scalar(
                    text("""
                    SELECT EXISTS (
                        SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database()
                          AND application_name = 'slotguard-expiry'
                          AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                    )
                """)
                ):
                    assert child.returncode is None, "Worker exited before waiting"
                    await blocker.execute(text("SELECT pg_stat_clear_snapshot()"))
                    await asyncio.sleep(0.025)
                # Prove that the process owns the due row before interrupting it.
                unlocked = (
                    select(Reservation.id)
                    .where(Reservation.id == rid)
                    .with_for_update(skip_locked=True)
                )
                assert await blocker.scalar(unlocked) is None
        finally:
            if child.returncode is None and sys.platform == "win32":
                # A Windows venv can launch the interpreter as a child of a shim.
                await asyncio.to_thread(
                    subprocess.run,
                    ["taskkill.exe", "/PID", str(child.pid), "/T", "/F"],
                    check=True,
                    timeout=10,
                )
            elif child.returncode is None:
                child.kill()
            await child.wait()
    async with sessions.begin() as db:
        await db.execute(text("SET LOCAL lock_timeout = '10s'"))
        row = await db.get(Reservation, rid, with_for_update=True)
        assert row.status == "HELD" and row.resolved_at is None

    await asyncio.to_thread(subprocess.run, WORKER, cwd=ROOT, check=True, timeout=30)
    async with sessions() as db:
        resolved = await db.get(Reservation, rid)
        assert (
            resolved.status == "EXPIRED" and resolved.resolved_at >= resolved.expires_at
        )
    assert await run_once(sessions, 1) == CleanupReport(0, 0)
