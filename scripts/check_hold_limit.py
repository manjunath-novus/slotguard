"""Bounded, loopback-only HTTP demo using two synthetic accounts."""

import argparse
import asyncio
from uuid import uuid4

import httpx
from race_holds import fixtures, require
from sqlalchemy import func, select

from slotguard.core.config import Settings
from slotguard.db.reservations import Reservation
from slotguard.db.session import open_resources


async def main(port: int, degraded: bool) -> None:
    settings = Settings()
    require(
        settings.environment != "production"
        and settings.db_host == "127.0.0.1"
        and settings.db_user == settings.db_name == "slotguard"
        and 1 <= port <= 65535,
        "Use the local development stack",
    )
    limit = settings.hold_rate_limit
    require(
        1 <= limit <= 60 and settings.hold_rate_window_seconds >= 15,
        "Demo requires a budget of 1 to 60 and a window of at least 15 seconds",
    )
    event = uuid4()
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15
        ) as client,
    ):
        expected = "degraded" if degraded else "ready"
        ready = await client.get("/health/ready")
        require(ready.json()["status"] == expected, f"Expected {expected} readiness")
        async with fixtures(resources, event, 1, users=2) as accounts:
            actor, other = accounts
            headers = {
                "Authorization": "Bearer " + actor.token,
                "Idempotency-Key": str(uuid4()),
            }
            payload = {"event_id": str(event), "seat_id": str(actor.seat)}
            path = "/api/v1/reservations"
            first = await client.post(path, json=payload, headers=headers)
            require(first.status_code == 201, "Expected a new hold")
            for _ in range(limit - 1):
                retry = await client.post(path, json=payload, headers=headers)
                require(
                    retry.status_code == 201
                    and retry.json() == first.json()
                    and retry.headers.get("Idempotency-Replayed") == "true",
                    "Replay failed",
                )
            extra = await client.post(path, json=payload, headers=headers)
            if degraded:
                require(
                    extra.status_code == 201 and extra.json() == first.json(),
                    "Expected replay during Redis outage",
                )
            else:
                require(
                    extra.status_code == 429
                    and extra.json()["code"] == "hold_rate_limited",
                    "Expected HTTP 429. Check API settings, clock and Redis.",
                )
                require(
                    0
                    < int(extra.headers["retry-after"])
                    <= settings.hold_rate_window_seconds,
                    "Invalid Retry-After",
                )
            rival = await client.post(
                path, json=payload, headers={"Authorization": "Bearer " + other.token}
            )
            require(
                rival.status_code == 409 and rival.json()["code"] == "seat_taken",
                "Expected account isolation and seat conflict",
            )
            async with resources.sessions() as db:
                count = await db.scalar(
                    select(func.count())
                    .select_from(Reservation)
                    .where(Reservation.seat_id == actor.seat)
                )
            require(count == 1, "Expected one persisted row")
            print(
                f"{limit} accepted attempts, next HTTP {extra.status_code}, other account HTTP {rival.status_code}, PostgreSQL rows {count}"
            )
    print("PASS hold budget and fixture cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--expect-degraded", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.port, args.expect_degraded))
