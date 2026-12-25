"""Local synthetic concert data with a real admin session."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation

from .auth_helpers import AuthCase


@dataclass
class Catalog:
    case: AuthCase
    title: str
    headers: dict[str, str]

    def payload(self, start: datetime | None = None) -> dict[str, str]:
        start = start or (datetime.now(UTC) + timedelta(days=7))
        return {"title": self.title, "venue": "Hall A", "starts_at": start.isoformat()}

    async def create(self, start: datetime | None = None) -> str:
        response = await self.case.client.post(
            "admin/events", headers=self.headers, json=self.payload(start)
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def role(self, role: str) -> None:
        async with self.case.sessions.begin() as db:
            await db.execute(
                update(User).where(User.email == self.case.email).values(role=role)
            )


@pytest.fixture
async def catalog(auth_case: AuthCase) -> AsyncIterator[Catalog]:
    c = auth_case
    assert (await c.client.post("auth/register", json=c.credentials)).status_code == 201
    login = await c.client.post("auth/login", json=c.credentials)
    assert login.status_code == 200
    show = Catalog(
        c,
        f"show-{uuid4().hex}",
        {"Authorization": "Bearer " + login.json()["access_token"]},
    )
    await show.role("ADMIN")
    try:
        yield show
    finally:
        async with c.sessions.begin() as db:
            events = select(Event.id).where(Event.title == show.title)
            seats = select(Seat.id).where(Seat.event_id.in_(events))
            await db.execute(delete(Reservation).where(Reservation.seat_id.in_(seats)))
            await db.execute(delete(Seat).where(Seat.event_id.in_(events)))
            await db.execute(delete(Event).where(Event.title == show.title))


@pytest.fixture
async def target(catalog: Catalog) -> dict[str, str]:
    event = await catalog.create()
    response = await catalog.case.client.post(
        f"admin/events/{event}/seats", headers=catalog.headers, json={"labels": ["A"]}
    )
    assert response.status_code == 201
    await catalog.role("USER")
    return {"event_id": event, "seat_id": response.json()["items"][0]["id"]}


@pytest.fixture
async def held(catalog: Catalog, target: dict[str, str]) -> str:
    response = await catalog.case.client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])
