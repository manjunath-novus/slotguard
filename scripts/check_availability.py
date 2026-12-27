"""Check the real HTTP summary, then hold and release a synthetic seat."""

import argparse
import asyncio
from uuid import uuid4

import httpx
from race_holds import fixtures, require

from slotguard.core.config import Settings
from slotguard.db.session import open_resources


async def main(port: int, degraded: bool) -> None:
    settings = Settings()
    require(
        settings.environment != "production"
        and settings.db_host == "127.0.0.1"
        and settings.db_name == "slotguard"
        and settings.db_user == "slotguard"
        and 1 <= port <= 65535,
        "Use local SlotGuard only",
    )
    event = uuid4()
    path = f"/api/v1/events/{event}/availability"
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15
        ) as client,
    ):
        ready = await client.get("/health/ready")
        expected = "degraded" if degraded else "ready"
        require(ready.json()["status"] == expected, f"Expected {expected} readiness")

        async def check(source: str, available: int) -> None:
            response = await client.get(path)
            require(response.status_code == 200, "Check the API image and database")
            data = response.json()
            observed = response.headers.get("X-Availability-Cache")
            print(observed, "available", data["available"], "held", data["held"])
            require(
                observed == ("BYPASS" if degraded else source),
                "Unexpected cache result. Check TTL and Redis.",
            )
            require(
                data["total"] == 2
                and data["available"] == available
                and data["held"] == 2 - available,
                "Wrong counts",
            )

        async with fixtures(resources, event, 2, users=1) as attempts:
            attempt = attempts[0]
            headers = {"Authorization": "Bearer " + attempt.token}
            await check("MISS", 2)
            await check("HIT", 2)
            response = await client.post(
                "/api/v1/reservations",
                headers=headers,
                json={"event_id": str(event), "seat_id": str(attempt.seat)},
            )
            require(response.status_code == 201, "Hold failed")
            await check("MISS", 1)
            await check("HIT", 1)
            cancelled = await client.post(
                f"/api/v1/reservations/{response.json()['id']}/cancel", headers=headers
            )
            require(cancelled.status_code == 200, "Cancellation failed")
            await check("MISS", 2)
            await check("HIT", 2)
    print("PASS availability and fixture cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--expect-degraded", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.port, args.expect_degraded))
