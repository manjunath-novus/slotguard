"""Run against a local API and its local database. Never print credentials."""

import argparse
import asyncio
import secrets
from uuid import uuid4

import httpx
from sqlalchemy import delete, update

from slotguard.core.config import Settings
from slotguard.db.inventory import User
from slotguard.db.session import open_resources


def expect(response: httpx.Response, code: int) -> None:
    label = f"{response.request.method} {response.request.url.path}"
    if response.status_code != code:
        raise SystemExit(f"{label} expected {code}, received {response.status_code}")
    print(label, code)


async def check(port: int) -> None:
    settings = Settings()
    if settings.db_host != "127.0.0.1" or settings.environment == "production":
        raise SystemExit("Use the local SlotGuard stack.")
    email = f"smoke-{uuid4().hex}@example.com"
    data = {"email": email, "password": secrets.token_urlsafe(24)}
    async with (
        open_resources(settings) as resources,
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}/api/v1/", timeout=15, trust_env=False
        ) as client,
    ):
        created = await client.post("auth/register", json=data)
        expect(created, 201)
        try:
            if created.json()["role"] != "USER":
                raise SystemExit("Unexpected registration role.")
            expect(await client.post("auth/register", json=data), 409)
            login = await client.post("auth/login", json=data)
            expect(login, 200)
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
            me = await client.get("auth/me")
            expect(me, 200)
            if me.json()["id"] != created.json()["id"]:
                raise SystemExit("Unexpected authenticated user.")
            for role, code in [("USER", 403), ("ADMIN", 200), ("USER", 403)]:
                # Update only the synthetic account and keep the same token.
                async with resources.sessions.begin() as db:
                    await db.execute(
                        update(User).where(User.email == email).values(role=role)
                    )
                expect(await client.get("admin/inventory/summary"), code)
            expect(await client.post("auth/logout"), 204)
            expect(await client.get("auth/me"), 401)
        finally:
            async with resources.sessions.begin() as db:
                await db.execute(delete(User).where(User.email == email))
    print("PASS live authentication")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    asyncio.run(check(parser.parse_args().port))
