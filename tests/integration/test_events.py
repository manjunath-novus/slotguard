"""Create through the admin API and read through unauthenticated endpoints."""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from slotguard.db.inventory import Event

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def test_create_and_fetch_by_id(catalog: Catalog) -> None:
    local = datetime.now(timezone(timedelta(hours=5, minutes=30))) + timedelta(days=3)
    event_id = await catalog.create(local)
    result = await catalog.case.client.get(f"events/{event_id}")
    assert result.status_code == 200
    body = result.json()
    assert body["id"] == event_id and body["title"] == catalog.title
    assert datetime.fromisoformat(body["starts_at"]) == local
    assert (await catalog.case.client.get(f"events/{uuid4()}")).status_code == 404


async def test_event_write_requires_current_admin(catalog: Catalog) -> None:
    client = catalog.case.client
    payload = catalog.payload()
    assert (await client.post("admin/events", json=payload)).status_code == 401
    await catalog.role("USER")
    assert (
        await client.post("admin/events", json=payload, headers=catalog.headers)
    ).status_code == 403
    await catalog.role("ADMIN")
    assert (
        await client.post("auth/logout", headers=catalog.headers)
    ).status_code == 204
    assert (
        await client.post("admin/events", json=payload, headers=catalog.headers)
    ).status_code == 401
    async with catalog.case.sessions() as db:
        assert (
            await db.scalar(select(Event).where(Event.title == catalog.title)) is None
        )


async def test_reject_started_event(catalog: Catalog) -> None:
    past = datetime.now(UTC) - timedelta(days=1)
    result = await catalog.case.client.post(
        "admin/events", json=catalog.payload(past), headers=catalog.headers
    )
    assert result.status_code == 422 and result.json()["code"] == "invalid_start"


async def test_equal_start_times_cross_page_boundary(catalog: Catalog) -> None:
    when = datetime.now(UTC) + timedelta(days=10)
    ids = sorted([await catalog.create(when) for _ in range(3)])
    cursor = f"{when.isoformat().replace('+00:00', 'Z')}~{UUID(int=0)}"
    for expected in ids:
        page = await catalog.case.client.get(
            "events", params={"limit": 1, "cursor": cursor}
        )
        assert page.status_code == 200
        body = page.json()
        assert [item["id"] for item in body["items"]] == [expected]
        cursor = body["next_cursor"]
    end = await catalog.case.client.get(
        "events", params={"cursor": f"9999-12-31T23:59:59Z~{UUID(int=0)}"}
    )
    assert end.json() == {"items": [], "next_cursor": None}


async def test_upcoming_excludes_past_concert(catalog: Catalog) -> None:
    async with catalog.case.sessions.begin() as db:
        ended = Event(
            title=catalog.title,
            venue="Hall A",
            starts_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.add(ended)
        await db.flush()
        identifier = str(ended.id)
    response = await catalog.case.client.get("events")
    assert response.status_code == 200
    assert all(record["id"] != identifier for record in response.json()["items"])
    assert (await catalog.case.client.get(f"events/{identifier}")).status_code == 200
