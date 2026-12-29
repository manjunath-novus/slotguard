"""Measure a bounded Locust workload against local SlotGuard, then reconcile every hold."""

import argparse
import asyncio
import json
import math
import platform
import sys
from collections import Counter
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from statistics import median
from typing import Any
from uuid import UUID, uuid4

import httpx
from race_holds import Attempt, fixtures, require
from sqlalchemy import func, select

from slotguard.core.config import Settings
from slotguard.db.inventory import Seat
from slotguard.db.reservations import Reservation
from slotguard.db.session import Resources, open_resources

PROFILES = {"smoke": (4, 2), "standard": (20, 10), "contention": (40, 10)}


async def workload(
    port: int, event: UUID, seats: list[UUID], clients: list[Attempt]
) -> dict[str, Any]:
    # Locust uses gevent. Keep its monkey patching out of SQLAlchemy's asyncio loop.
    payload = json.dumps(
        {
            "port": port,
            "event": str(event),
            "seats": list(map(str, seats)),
            "tokens": [c.token for c in clients],
        }
    ).encode()
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).with_name("locust_worker.py")),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(120):
            output, _ = await child.communicate(payload)
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    require(child.returncode == 0, "Locust failed. Run with --group benchmark.")
    return json.loads(output)


def summarize(samples: list[list[Any]], seconds: float) -> dict[str, Any]:
    times = sorted(row[2] for row in samples)
    n = len(times)
    require(n > 0 and seconds > 0, "No measurements")
    return {
        "requests": n,
        "failures": sum(row[3] for row in samples),
        "http": dict(sorted(Counter(row[1] for row in samples).items())),
        "requests_per_second": round(n / seconds, 2),
        "mean_ms": round(sum(times) / n, 3),
        "p95_ms": round(times[math.ceil(0.95 * n) - 1], 3),
        "p99_ms": round(times[math.ceil(0.99 * n) - 1], 3),
    }


async def reconcile(
    resources: Resources,
    event: UUID,
    seats: list[UUID],
    clients: list[Attempt],
    wins: list[list[Any]],
) -> None:
    expected = {
        (UUID(seat), UUID(reservation), clients[user].owner)
        for user, seat, reservation in wins
    }
    require(
        len(wins) == len(seats) and {w[0] for w in expected} == set(seats),
        "Expected one HTTP winner per seat",
    )
    async with resources.sessions() as db:
        rows = (
            await db.execute(
                select(
                    Seat.id,
                    Reservation.id,
                    Reservation.user_id,
                    Seat.is_enabled,
                    Seat.version,
                    Reservation.status,
                    Reservation.expires_at > func.statement_timestamp(),
                )
                .outerjoin(Reservation, Reservation.seat_id == Seat.id)
                .where(Seat.event_id == event)
            )
        ).all()
    require(
        len(rows) == len(seats) and {tuple(row[:3]) for row in rows} == expected,
        "PostgreSQL inventory or owner mismatch",
    )
    require(
        all(
            enabled and revision == 1 and status == "HELD" and active
            for _, _, _, enabled, revision, status, active in rows
        ),
        "Changed inventory or non-live reservation",
    )


async def main(profile: str, port: int) -> Path:
    settings = Settings()
    require(
        settings.environment in {"development", "testing"}
        and settings.db_host == settings.redis_host == "127.0.0.1"
        and settings.db_user == settings.db_name == "slotguard"
        and 1 <= port <= 65535,
        "Use local SlotGuard only",
    )
    users, rounds = PROFILES[profile]
    event = uuid4()
    print(f"Run {event} | {profile} | {users} customers | {rounds} rounds", flush=True)
    report = {
        "run": str(event),
        "utc": datetime.now(UTC).isoformat(),
        "profile": profile,
        "users": users,
        "rounds": rounds,
        "platform": platform.system(),
        "python": platform.python_version(),
        "locust": version("locust"),
        "port": port,
    }
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10
        ) as client,
    ):
        ready = await client.get("/health/ready")
        require(
            ready.status_code == 200 and ready.json()["status"] == "ready",
            "API must be ready",
        )
        async with fixtures(resources, event, rounds * 2, users=users) as clients:
            # fixtures assigns seat i modulo inventory size; every profile covers all seats.
            seats = [c.seat for c in clients[: rounds * 2]]
            require(len(set(seats)) == rounds * 2, "Fixture inventory incomplete")
            path = f"/api/v1/events/{event}/availability"
            for _ in range(3):
                warm = await client.get(path)
                require(
                    warm.status_code == 200 and warm.json()["available"] == len(seats),
                    "Warm-up failed. Check the API and database match.",
                )
            result = await workload(port, event, seats, clients)
            seconds = result["seconds"]
            samples = result["samples"]
            total = summarize(samples, seconds)
            reads = summarize([s for s in samples if s[0] == "availability"], seconds)
            holds = summarize([s for s in samples if s[0] == "hold"], seconds)
            report.update(
                seconds=round(seconds, 6),
                overall=total,
                availability=reads,
                hold=holds,
                cache=result["cache"],
            )
            print(json.dumps(report, indent=2))
            require(
                total["failures"] == 0
                and reads["http"] == {200: 3 * rounds * users}
                and holds["http"]
                == {201: len(seats), 409: rounds * users - len(seats)},
                "Unexpected HTTP results. Inspect the status counts and API logs.",
            )
            await reconcile(resources, event, seats, clients, result["wins"])
            final = await client.get(path)
            require(
                final.status_code == 200
                and final.json()["held"] == len(seats)
                and final.json()["available"] == 0,
                "Summary disagrees with PostgreSQL",
            )
        async with resources.sessions() as db:
            require(
                await db.scalar(
                    select(func.count()).select_from(Seat).where(Seat.event_id == event)
                )
                == 0,
                "Fixture seats remain after cleanup",
            )
    report.update(verified_holds=len(seats), cleanup=True)
    destination = Path("benchmarks/output") / f"{profile}-{event}.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"PASS {len(seats)} verified holds and fixture cleanup | {destination}")
    return destination


async def repeat(profile: str, port: int, runs: int) -> None:
    reports = [await main(profile, port) for _ in range(runs)]
    if runs == 1:
        return
    data = [json.loads(path.read_text(encoding="utf-8")) for path in reports]
    summary = {
        "profile": profile,
        "reports": [path.name for path in reports],
        "median_overall_rps": median(r["overall"]["requests_per_second"] for r in data),
        "median_hold_p95_ms": median(r["hold"]["p95_ms"] for r in data),
        "median_hold_p99_ms": median(r["hold"]["p99_ms"] for r in data),
        "median_read_p95_ms": median(r["availability"]["p95_ms"] for r in data),
    }
    target = reports[0].with_name(f"series-{profile}-{uuid4()}.json")
    target.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("Medians across verified runs", json.dumps(summary, indent=2), target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="smoke")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--repeat", type=int, choices=[1, 3, 5], default=1)
    args = parser.parse_args()
    asyncio.run(repeat(args.profile, args.port, args.repeat))
