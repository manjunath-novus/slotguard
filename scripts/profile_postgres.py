"""Explain local inventory queries and measure the reservation service under contention."""

import argparse
import asyncio
import json
import math
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from race_holds import Attempt, fixtures, require
from sqlalchemy import event, func, select, text

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.config import Settings
from slotguard.core.errors import AppError
from slotguard.db.reservations import Reservation
from slotguard.db.session import Resources, open_resources
from slotguard.repositories.availability import SUMMARY
from slotguard.schemas.reservations import HoldRequest
from slotguard.services.reservations import hold

# Same partial-index predicate as the claim and availability paths.
ACTIVE = """
SELECT status, expires_at FROM reservations
WHERE seat_id = :seat AND status IN ('HELD', 'CONFIRMED')
"""
LOCK = (
    "SELECT is_enabled FROM seats WHERE event_id = :event_id AND id = :seat FOR UPDATE"
)
PLAN = "EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) "


async def plans(resources: Resources) -> dict[str, Any]:
    # Schema copies are local to this connection. Never ANALYZE application tables.
    async with resources.sessions.begin() as db:
        await db.execute(text("SET LOCAL statement_timeout = '30s'"))
        for table in ("events", "seats", "reservations"):
            await db.execute(
                text(
                    f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL) ON COMMIT DROP"
                )
            )
        await db.execute(
            text("""
            INSERT INTO pg_temp.events (title, venue, starts_at)
            SELECT 'Concert ' || n, 'Hall', now() + interval '1 day'
            FROM generate_series(1, 50) n
        """)
        )
        await db.execute(
            text("""
            INSERT INTO pg_temp.seats (event_id, label)
            SELECT e.id, 'S-' || n FROM pg_temp.events e CROSS JOIN generate_series(1, 200) n
        """)
        )
        await db.execute(
            text("""
            INSERT INTO pg_temp.reservations (seat_id, user_id, status, held_at, expires_at, resolved_at)
            SELECT s.id, gen_random_uuid(), 'EXPIRED', now() - n * interval '1 day',
                   now() - n * interval '1 day' + interval '5 minutes',
                   now() - n * interval '1 day' + interval '6 minutes'
            FROM pg_temp.seats s CROSS JOIN generate_series(1, 4) n
        """)
        )
        await db.execute(
            text("""
            INSERT INTO pg_temp.reservations (seat_id, user_id, expires_at)
            SELECT id, gen_random_uuid(), now() + interval '1 hour'
            FROM pg_temp.seats WHERE label LIKE '%0'
        """)
        )
        for table in ("events", "seats", "reservations"):
            await db.execute(text(f"ANALYZE pg_temp.{table}"))
        event_id, seat = (
            await db.execute(
                text("""
            SELECT event_id, id FROM pg_temp.seats WHERE label = 'S-10' LIMIT 1
        """)
            )
        ).one()
        params = {"event_id": event_id, "seat": seat}
        summary = (await db.execute(SUMMARY, params)).mappings().one()
        require(
            (summary["available"], summary["held"]) == (180, 20),
            "Unexpected fixture counts",
        )
        result = {}
        for name, query in (
            ("availability", SUMMARY.text),
            ("seat_lock", LOCK),
            ("active", ACTIVE),
        ):
            raw = (await db.execute(text(PLAN + query), params)).scalar_one()
            report = (json.loads(raw) if isinstance(raw, str) else raw)[0]
            require(report["Plan"]["Actual Rows"] == 1, f"Unexpected {name} plan")
            result[name] = report
        return result


@dataclass
class Sample:
    started: float = field(default_factory=perf_counter)
    checkout_ms: float | None = None
    lock_ms: float | None = None
    sql_start: float = 0
    statements: Counter[str] = field(default_factory=Counter)


current: ContextVar[Sample | None] = ContextVar("current", default=None)


def checkout(*_: Any) -> None:
    if sample := current.get():
        sample.checkout_ms = 1000 * (perf_counter() - sample.started)


def before(_conn: Any, _cursor: Any, sql: str, *_: Any) -> None:
    if sample := current.get():
        sample.statements[sql.strip().split()[0].upper()] += 1
        sample.sql_start = perf_counter()


def after(_conn: Any, _cursor: Any, sql: str, *_: Any) -> None:
    sample = current.get()
    if sample and "FROM seats" in sql and "FOR UPDATE" in sql:
        sample.lock_ms = 1000 * (perf_counter() - sample.sql_start)


def distribution(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "median": round(median(ordered), 3),
        "p95": round(ordered[math.ceil(len(ordered) * 0.95) - 1], 3),
    }


async def burst(
    resources: Resources, cache: AvailabilityCache, users: int
) -> dict[str, Any]:
    event_id = uuid4()
    gate = asyncio.Barrier(users)
    samples: list[Sample] = []

    async def send(c: Attempt) -> tuple[UUID, UUID] | None:
        data = HoldRequest(event_id=event_id, seat_id=c.seat)
        async with resources.sessions() as db:
            await gate.wait()
            sample = Sample()
            token = current.set(sample)
            try:
                view, replayed = await hold(db, c.token, data, 300, cache)
                require(not replayed and view.seat_id == c.seat, "Unexpected winner")
                return view.id, c.owner
            except AppError as exc:
                if exc.status != 409 or exc.problem.code != "seat_taken":
                    raise
                return None
            finally:
                current.reset(token)
                samples.append(sample)

    async with fixtures(resources, event_id, 1, users=users) as clients:
        async with asyncio.timeout(30), asyncio.TaskGroup() as group:
            tasks = [group.create_task(send(c)) for c in clients]
        winners = [task.result() for task in tasks if task.result() is not None]
        async with resources.sessions() as db:
            rows = (
                await db.execute(
                    select(
                        Reservation.id,
                        Reservation.user_id,
                        Reservation.status,
                        Reservation.expires_at > func.statement_timestamp(),
                    ).where(Reservation.seat_id == clients[0].seat)
                )
            ).all()
        require(
            len(rows) == 1
            and winners == [tuple(rows[0][:2])]
            and rows[0][2] == "HELD"
            and rows[0][3],
            "HTTP-independent winner check failed",
        )
    acquisition = [s.checkout_ms for s in samples if s.checkout_ms is not None]
    locks = [s.lock_ms for s in samples if s.lock_ms is not None]
    require(len(acquisition) == len(locks) == users, "Incomplete SQL measurements")
    counts = sum((s.statements for s in samples), Counter())
    return {
        "users": users,
        "created": 1,
        "seat_taken": users - 1,
        "acquisition_ms": distribution(acquisition),
        "seat_statement_ms": distribution(locks),
        "statements": dict(counts),
        "statement_count": sum(counts.values()),
    }


async def main(users: int) -> None:
    settings = Settings()
    require(
        settings.environment in {"development", "testing"}
        and settings.db_host == "127.0.0.1"
        and settings.db_name == settings.db_user == "slotguard",
        "Local SlotGuard database required",
    )
    async with open_resources(settings) as resources:
        async with resources.sessions() as session:
            engine = session.bind.sync_engine
            version = await session.scalar(text("SHOW server_version"))
        report = {
            "postgres": version,
            "pool_size": settings.db_pool_size,
            "max_overflow": settings.db_max_overflow,
            "plans": await plans(resources),
        }
        cache = AvailabilityCache(
            resources.cache, settings.model_copy(update={"availability_ttl_seconds": 0})
        )
        listeners = [
            ("checkout", checkout),
            ("before_cursor_execute", before),
            ("after_cursor_execute", after),
        ]
        for name, listener in listeners:
            event.listen(engine, name, listener)
        try:
            await burst(resources, cache, users)
            measurements = [await burst(resources, cache, users) for _ in range(3)]
        finally:
            for name, listener in listeners:
                event.remove(engine, name, listener)
    report["bursts"] = measurements
    destination = Path("benchmarks/output") / f"postgres-{uuid4()}.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, plan in report["plans"].items():
        root = plan["Plan"]
        print(
            name,
            root["Node Type"],
            plan["Execution Time"],
            "ms",
            root["Local Hit Blocks"],
            "local buffer hits",
        )
    for row in measurements:
        print(json.dumps(row))
    print("PASS query plans, one winner per burst and fixture cleanup", destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, choices=(4, 10, 20, 40), default=20)
    asyncio.run(main(parser.parse_args().users))
