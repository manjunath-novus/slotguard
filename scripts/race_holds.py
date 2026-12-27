"""Run a bounded HTTP correctness check against the local SlotGuard database."""

import argparse
import asyncio
import math
import secrets
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from sqlalchemy import delete, func, insert, select

from slotguard.core.config import Settings
from slotguard.db.access import AccessSession
from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation
from slotguard.db.session import Resources, open_resources
from slotguard.services.access import token_digest

CLIENTS = 100


@dataclass(frozen=True)
class Attempt:
    owner: UUID
    seat: UUID
    token: str = field(repr=False)


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise RuntimeError(reason)


@asynccontextmanager
async def fixtures(
    resources: Resources, event: UUID, count: int, *, users: int = CLIENTS
) -> AsyncIterator[list[Attempt]]:
    seats = [uuid4() for _ in range(count)]
    clients = [
        Attempt(uuid4(), seats[i % count], secrets.token_urlsafe(32))
        for i in range(users)
    ]
    owners = [c.owner for c in clients]
    # No usable password. Seed distinct short-lived sessions outside the timed burst.
    async with resources.sessions.begin() as db:
        await db.execute(
            insert(Event).values(
                id=event,
                title=f"Race {event}",
                venue="Test hall",
                starts_at=func.now() + timedelta(days=1),
            )
        )
        await db.execute(
            insert(Seat),
            [
                {"id": s, "label": f"A-{i:02}", "event_id": event}
                for i, s in enumerate(seats, 1)
            ],
        )
        await db.execute(
            insert(User),
            [
                {"id": u, "email": f"{u}@example.invalid", "password_hash": "!"}
                for u in owners
            ],
        )
        await db.execute(
            insert(AccessSession).values(expires_at=func.now() + timedelta(minutes=5)),
            [
                {"user_id": c.owner, "token_digest": token_digest(c.token)}
                for c in clients
            ],
        )
    try:
        yield clients
    finally:
        # Delete only rows belonging to this invocation. A foreign claim must not be erased.
        async with resources.sessions.begin() as db:
            await db.execute(
                delete(Reservation).where(
                    Reservation.seat_id.in_(seats), Reservation.user_id.in_(owners)
                )
            )
            await db.execute(
                delete(Seat).where(Seat.event_id == event, Seat.id.in_(seats))
            )
            await db.execute(delete(Event).where(Event.id == event))
            await db.execute(delete(User).where(User.id.in_(owners)))


async def race(client: httpx.AsyncClient, resources: Resources, count: int) -> None:
    event = uuid4()
    print(f"Run {event} | {CLIENTS} users | {count} seat(s)", flush=True)
    async with fixtures(resources, event, count) as clients:
        gate = asyncio.Barrier(CLIENTS + 1)

        async def send(c: Attempt) -> tuple[httpx.Response, float]:
            await gate.wait()
            start = perf_counter()
            response = await client.post(
                "/api/v1/reservations",
                headers={"Authorization": "Bearer " + c.token},
                json={"seat_id": str(c.seat), "event_id": str(event)},
            )
            return response, (perf_counter() - start) * 1000

        # Release all request tasks together. The server pool controls actual SQL parallelism.
        async with asyncio.timeout(60), asyncio.TaskGroup() as group:
            jobs = [group.create_task(send(c)) for c in clients]
            while gate.n_waiting < CLIENTS:
                await asyncio.sleep(0)
            start = perf_counter()
            await gate.wait()
        elapsed = perf_counter() - start
        replies = [j.result() for j in jobs]
        statuses = Counter(r.status_code for r, _ in replies)
        print("HTTP", dict(sorted(statuses.items())))
        require(
            statuses == Counter({201: count, 409: CLIENTS - count}),
            "Unexpected status totals",
        )
        winners: dict[UUID, tuple[UUID, UUID]] = {}
        for c, (r, _) in zip(clients, replies, strict=True):
            body = r.json()
            if r.status_code == 409:
                require(body.get("code") == "seat_taken", "Wrong conflict reason")
                continue
            require(
                body["status"] == "HELD" and UUID(body["seat_id"]) == c.seat,
                "Wrong hold",
            )
            require(c.seat not in winners, "Two successes for one seat")
            winners[c.seat] = (UUID(body["id"]), c.owner)

        async with resources.sessions() as db:
            rows = (
                await db.execute(
                    select(
                        Seat.id,
                        Seat.is_enabled,
                        Seat.version,
                        Reservation.id,
                        Reservation.user_id,
                        Reservation.status,
                        Reservation.expires_at > func.statement_timestamp(),
                    )
                    .outerjoin(Reservation, Reservation.seat_id == Seat.id)
                    .where(Seat.event_id == event)
                )
            ).all()
        require(
            len(rows) == count and {row[0] for row in rows} == set(winners),
            "Wrong inventory or history count",
        )
        for seat, enabled, version, rid, owner, status, active in rows:
            require(
                enabled and version == 1 and active and status == "HELD",
                "Unexpected database state",
            )
            require(winners[seat] == (rid, owner), "HTTP and database winners differ")
        page = await client.get(f"/api/v1/events/{event}/seats")
        require(page.status_code == 200, "Seat map unavailable")
        items = page.json()["items"]
        require(
            len(items) == count
            and all(r["state"] == "HELD" for r in items)
            and {UUID(r["id"]) for r in items} == set(winners),
            "Seat map disagrees with database",
        )
        print(
            f"PostgreSQL: {len(rows)} live holds, one matching owner per seat, inventory unchanged"
        )
        times = sorted(ms for _, ms in replies)
        print(
            f"Local burst: {CLIENTS / elapsed:.1f} responses/s, mean {sum(times) / CLIENTS:.1f} ms, "
            f"p95 {times[math.ceil(0.95 * CLIENTS) - 1]:.1f} ms, p99 {times[math.ceil(0.99 * CLIENTS) - 1]:.1f} ms"
        )
    print("PASS race and fixture cleanup")


async def main(port: int, seats: int, degraded: bool) -> None:
    settings = Settings()
    require(
        settings.environment in {"development", "testing"}
        and settings.db_host == "127.0.0.1"
        and settings.db_name == "slotguard"
        and settings.db_user == "slotguard",
        "Use the local SlotGuard database only",
    )
    require(1 <= port <= 65535, "Invalid port")
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            timeout=30,
            limits=httpx.Limits(max_connections=CLIENTS, max_keepalive_connections=10),
        ) as client,
    ):
        ready = await client.get("/health/ready")
        expected = "degraded" if degraded else "ready"
        require(
            ready.status_code == 200 and ready.json()["status"] == expected,
            f"Expected {expected} API. Check /health/ready.",
        )
        print("Readiness:", expected)
        await race(client, resources, seats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--seats", type=int, choices=[1, 10], default=1)
    parser.add_argument(
        "--expect-degraded",
        action="store_true",
        help="Require degraded readiness before testing",
    )
    args = parser.parse_args()
    asyncio.run(main(args.port, args.seats, args.expect_degraded))
