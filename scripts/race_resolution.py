"""Race an owner's commands against a local API and inspect committed rows."""

import argparse
import asyncio
import secrets
from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import delete, func, select

from slotguard.core.config import Settings
from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation
from slotguard.db.session import Resources, open_resources


def require(ok: bool, message: str) -> None:
    if not ok:
        raise RuntimeError(message)


async def exercise(
    client: httpx.AsyncClient,
    resources: Resources,
    event: UUID,
    seat: UUID,
    owner: UUID,
    actions: list[str],
) -> None:
    payload = {"event_id": str(event), "seat_id": str(seat)}
    held = await client.post("reservations", json=payload)
    require(held.status_code == 201, f"Hold failed ({held.status_code})")
    rid = UUID(held.json()["id"])
    path = f"reservations/{rid}"
    gate = asyncio.Barrier(len(actions))

    async def send(action: str) -> httpx.Response:
        await gate.wait()
        return await client.post(f"{path}/{action}")

    async with asyncio.timeout(30), asyncio.TaskGroup() as group:
        tasks = [group.create_task(send(action)) for action in actions]
    replies = [task.result() for task in tasks]
    codes = Counter(r.status_code for r in replies)
    expected = (
        Counter({200: len(actions)})
        if len(set(actions)) == 1
        else Counter({200: 1, 409: 1})
    )
    require(codes == expected, f"Unexpected statuses {codes}")
    winner = next(r.json() for r in replies if r.status_code == 200)
    states = {"confirm": "CONFIRMED", "cancel": "CANCELLED"}
    for cmd, reply in zip(actions, replies, strict=True):
        if reply.status_code == 200:
            require(
                reply.json() == winner and winner["status"] == states[cmd],
                "Different success outcomes",
            )
        else:
            require(
                reply.json()["code"] == "reservation_resolved",
                "Unexpected conflict reason",
            )
    require(
        winner["id"] == str(rid) and winner["seat_id"] == str(seat), "Wrong reservation"
    )
    async with resources.sessions() as db:
        rows = (
            await db.scalars(select(Reservation).where(Reservation.seat_id == seat))
        ).all()
        require(len(rows) == 1, "Unexpected reservation count")
        row = rows[0]
        require(
            row.id == rid and row.user_id == owner and row.status == winner["status"],
            "Wrong owner or state",
        )
        require(
            row.resolved_at == datetime.fromisoformat(winner["resolved_at"])
            and row.resolved_at is not None
            and row.held_at <= row.resolved_at < row.expires_at,
            "Wrong resolution timestamp",
        )
    detail = await client.get(path)
    require(detail.status_code == 200 and detail.json() == winner, "Owner read differs")
    page = await client.get(f"events/{event}/seats")
    public = next(item for item in page.json()["items"] if item["id"] == str(seat))
    available = winner["status"] == "CANCELLED"
    require(
        public["state"] == ("AVAILABLE" if available else "CONFIRMED"),
        "Incorrect availability",
    )
    retry = await client.post("reservations", json=payload)
    if available:
        require(
            retry.status_code == 201 and retry.json()["id"] != str(rid),
            "Seat not released",
        )
    else:
        require(
            retry.status_code == 409 and retry.json()["code"] == "seat_taken",
            "Confirmed seat reopened",
        )
    print(
        f"{dict(Counter(actions))} -> HTTP {dict(codes)}, {row.status}, verified owner, timestamp and availability"
    )


async def main(port: int, degraded: bool) -> None:
    s = Settings()
    require(
        s.environment in {"development", "testing"}
        and s.db_host == "127.0.0.1"
        and s.db_name == "slotguard"
        and s.db_user == "slotguard"
        and 1 <= port <= 65535,
        "Use only the local development stack",
    )
    event = uuid4()
    seats = [uuid4() for _ in range(3)]
    email = f"resolve-{event.hex}@example.com"
    credentials = {"email": email, "password": secrets.token_urlsafe(24)}
    async with (
        open_resources(s) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False, timeout=20
        ) as client,
    ):
        ready = await client.get(f"http://127.0.0.1:{port}/health/ready")
        expected = "degraded" if degraded else "ready"
        require(
            ready.status_code == 200 and ready.json()["status"] == expected,
            "Check API readiness",
        )
        print(f"Run {event}, readiness {expected}")
        reg = await client.post("auth/register", json=credentials)
        require(reg.status_code == 201, "Registration failed")
        owner = UUID(reg.json()["id"])
        try:
            login = await client.post("auth/login", json=credentials)
            require(login.status_code == 200, "Login failed")
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
            async with resources.sessions.begin() as db:
                require(
                    await db.scalar(select(User.email).where(User.id == owner))
                    == email,
                    "CLI and API database mismatch",
                )
                db.add(
                    Event(
                        id=event,
                        title=f"Resolve {event}",
                        venue="Test",
                        starts_at=func.now() + timedelta(days=1),
                    )
                )
                await db.flush()
                db.add_all(
                    Seat(id=seat, event_id=event, label=f"R-{i}")
                    for i, seat in enumerate(seats, 1)
                )
            await exercise(
                client, resources, event, seats[0], owner, ["confirm", "cancel"]
            )
            await exercise(client, resources, event, seats[1], owner, ["confirm"] * 10)
            await exercise(client, resources, event, seats[2], owner, ["cancel"] * 10)
        finally:
            async with resources.sessions.begin() as db:
                await db.execute(
                    delete(Reservation).where(
                        Reservation.seat_id.in_(seats), Reservation.user_id == owner
                    )
                )
                await db.execute(
                    delete(Seat).where(Seat.event_id == event, Seat.id.in_(seats))
                )
                await db.execute(delete(Event).where(Event.id == event))
                await db.execute(
                    delete(User).where(User.id == owner, User.email == email)
                )
        print("PASS resolution races and fixture cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--expect-degraded", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.port, args.expect_degraded))
