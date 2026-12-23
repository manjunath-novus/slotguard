"""Exercise a local concert and two simultaneous edits through the live HTTP API."""

import argparse
import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import delete, select, update

from slotguard.core.config import Settings
from slotguard.db.inventory import Event, Seat, User
from slotguard.db.session import open_resources


def expect(response: httpx.Response, status: int) -> None:
    name = f"{response.request.method} {response.request.url.path}"
    if response.status_code != status:
        raise SystemExit(f"{name} expected {status}, received {response.status_code}")
    print(name, status)


async def check(port: int) -> None:
    settings = Settings()
    if settings.db_host != "127.0.0.1" or settings.environment == "production":
        raise SystemExit("Run only with the local development stack.")
    tag = uuid4().hex
    title = f"Inventory test {tag}"
    email = f"inventory-{tag}@example.com"
    credentials = {"email": email, "password": secrets.token_urlsafe(24)}
    event = {
        "title": title,
        "venue": "Hall A",
        "starts_at": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
    }
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False, timeout=15
        ) as client,
    ):
        expect(await client.post("auth/register", json=credentials), 201)
        try:
            login = await client.post("auth/login", json=credentials)
            expect(login, 200)
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            expect(await client.post("admin/events", json=event, headers=headers), 403)
            async with resources.sessions.begin() as db:
                await db.execute(
                    update(User).where(User.email == email).values(role="ADMIN")
                )
            created = await client.post("admin/events", json=event, headers=headers)
            expect(created, 201)
            path = f"events/{created.json()['id']}/seats"
            batch = await client.post(
                "admin/" + path, headers=headers, json={"labels": ["A-01", "A-02"]}
            )
            expect(batch, 201)
            conflict = await client.post(
                "admin/" + path, headers=headers, json={"labels": ["A-01", "A-03"]}
            )
            expect(conflict, 409)
            page = await client.get(path)
            expect(page, 200)
            rows = page.json()["items"]
            if [r["label"] for r in rows] != ["A-01", "A-02"]:
                raise SystemExit("Conflicting batch left unexpected rows")
            edit_path = f"admin/{path}/{rows[0]['id']}"
            command = {"is_enabled": False, "expected_version": 1}
            replies = await asyncio.gather(
                *(
                    client.patch(edit_path, headers=headers, json=command)
                    for _ in range(2)
                )
            )
            winner, stale = sorted(replies, key=lambda r: r.status_code)
            expect(winner, 200)
            expect(stale, 409)
            if stale.json()["code"] != "stale_version":
                raise SystemExit("Unexpected conflict")
            page = await client.get(path)
            expect(page, 200)
            if [(r["state"], r["version"]) for r in page.json()["items"]] != [
                ("DISABLED", 2),
                ("AVAILABLE", 1),
            ]:
                raise SystemExit("Unexpected seat map after concurrent edits")
            async with resources.sessions() as db:
                result = await db.execute(
                    select(Seat.label, Seat.is_enabled, Seat.version)
                    .join(Event)
                    .where(Event.title == title)
                    .order_by(Seat.label)
                )
                if result.all() != [("A-01", False, 2), ("A-02", True, 1)]:
                    raise SystemExit("PostgreSQL differs from the public seat map")
        finally:
            async with resources.sessions.begin() as db:
                ids = select(Event.id).where(Event.title == title)
                await db.execute(delete(Seat).where(Seat.event_id.in_(ids)))
                await db.execute(delete(Event).where(Event.title == title))
                await db.execute(delete(User).where(User.email == email))
    print("PASS live inventory")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    asyncio.run(check(parser.parse_args().port))
