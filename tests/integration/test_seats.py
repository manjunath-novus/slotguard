"""Verify seat mutations, transitions, public reads and races against PostgreSQL."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def add(c: Catalog, event: str, labels: list[str]) -> Response:
    return await c.case.client.post(
        f"admin/events/{event}/seats", headers=c.headers, json={"labels": labels}
    )


async def edit(
    c: Catalog, event: str, seat: str, enabled: bool = False, version: int = 1
) -> Response:
    return await c.case.client.patch(
        f"admin/events/{event}/seats/{seat}",
        headers=c.headers,
        json={"is_enabled": enabled, "expected_version": version},
    )


async def test_create_and_paginate_seats(catalog: Catalog) -> None:
    event = await catalog.create()
    client = catalog.case.client
    path = f"events/{event}/seats"
    assert (await client.get(path)).json() == {"items": [], "next_after": None}
    response = await add(catalog, event, ["A-03", "A-01", "A-02"])
    assert response.status_code == 201
    page = await client.get(path, params={"limit": 2})
    assert page.headers["cache-control"] == "no-store"
    body = page.json()
    assert [row["label"] for row in body["items"]] == ["A-01", "A-02"]
    assert body["next_after"] == "A-02"
    last = (await client.get(path, params={"after": body["next_after"]})).json()
    assert last["next_after"] is None
    assert [(r["label"], r["state"], r["version"]) for r in last["items"]] == [
        ("A-03", "AVAILABLE", 1)
    ]


async def test_batch_conflict_rolls_back_new_labels(catalog: Catalog) -> None:
    event = await catalog.create()
    assert (await add(catalog, event, ["B"])).status_code == 201
    failed = await add(catalog, event, ["A", "B", "C"])
    assert failed.status_code == 409 and failed.json()["code"] == "seat_label_conflict"
    async with catalog.case.sessions() as db:
        assert (
            await db.scalars(select(Seat.label).where(Seat.event_id == UUID(event)))
        ).all() == ["B"]


async def test_admin_only_and_event_scoping(catalog: Catalog) -> None:
    event = await catalog.create()
    other = await catalog.create()
    seat = (await add(catalog, event, ["A"])).json()["items"][0]["id"]
    assert (await edit(catalog, other, seat)).status_code == 404
    assert (await add(catalog, str(uuid4()), ["A"])).status_code == 404
    assert (await add(catalog, other, ["A"])).status_code == 201
    assert (await add(catalog, event, ["B", "B"])).status_code == 422
    await catalog.role("USER")
    assert (await add(catalog, event, ["B"])).status_code == 403
    assert (await edit(catalog, event, seat)).status_code == 403
    assert (await catalog.case.client.get(f"events/{event}/seats")).status_code == 200


async def test_started_event_inventory_closed(catalog: Catalog) -> None:
    event = await catalog.create()
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(Event)
            .where(Event.id == UUID(event))
            .values(starts_at=datetime.now(UTC) - timedelta(days=1))
        )
    assert (await add(catalog, event, ["A"])).status_code == 409
    assert (await catalog.case.client.get(f"events/{event}/seats")).json()[
        "code"
    ] == "event_started"


@pytest.mark.concurrency
async def test_overlapping_batches_commit_one_whole_set(catalog: Catalog) -> None:
    event = await catalog.create()
    batches = [["B", "A", "X"], ["A", "B", "Y"]]
    results = await asyncio.gather(*(add(catalog, event, batch) for batch in batches))
    codes = [r.status_code for r in results]
    assert sorted(codes) == [201, 409]
    async with catalog.case.sessions() as db:
        actual = await db.scalars(
            select(Seat.label).where(Seat.event_id == UUID(event))
        )
        assert set(actual) == set(batches[codes.index(201)])


@pytest.mark.concurrency
async def test_same_version_has_one_winner(catalog: Catalog) -> None:
    event = await catalog.create()
    seat = (await add(catalog, event, ["A"])).json()["items"][0]["id"]
    results = await asyncio.gather(
        edit(catalog, event, seat), edit(catalog, event, seat)
    )
    success, conflict = sorted(results, key=lambda r: r.status_code)
    assert success.status_code == 200 and success.json()["version"] == 2
    assert conflict.status_code == 409 and conflict.json()["code"] == "stale_version"
    page = (await catalog.case.client.get(f"events/{event}/seats")).json()
    assert page["items"][0]["state"] == "DISABLED"
    enabled = await edit(catalog, event, seat, True, 2)
    assert enabled.status_code == 200 and enabled.json()["version"] == 3


async def claim(c: Catalog, seat: str, status: str) -> None:
    async with c.case.sessions.begin() as db:
        uid = await db.scalar(select(User.id).where(User.email == c.case.email))
        row = Reservation(
            user_id=uid,
            seat_id=UUID(seat),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        db.add(row)
        await db.flush()
        if status != "HELD":
            row.status = status


@pytest.mark.parametrize("state", ["HELD", "CONFIRMED", "CANCELLED"])
async def test_availability_and_disable_rule(catalog: Catalog, state: str) -> None:
    event = await catalog.create()
    seat = (await add(catalog, event, ["A"])).json()["items"][0]["id"]
    await claim(catalog, seat, state)
    path = f"events/{event}/seats"
    row = (await catalog.case.client.get(path)).json()["items"][0]
    assert set(row) == {"id", "label", "version", "is_enabled", "state"}
    assert row["state"] == ("AVAILABLE" if state == "CANCELLED" else state)
    result = await edit(catalog, event, seat)
    if state == "CANCELLED":
        assert result.status_code == 200
    else:
        assert result.status_code == 409 and result.json()["code"] == "seat_in_use"
        assert (await catalog.case.client.get(path)).json()["items"][0] == row


async def test_database_rejects_hold_on_disabled_seat(catalog: Catalog) -> None:
    event = await catalog.create()
    seat = (await add(catalog, event, ["A"])).json()["items"][0]["id"]
    assert (await edit(catalog, event, seat)).status_code == 200
    with pytest.raises(IntegrityError, match="fk_reservations_seat_enabled"):
        await claim(catalog, seat, "HELD")


async def test_overdue_hold_requires_explicit_release(catalog: Catalog) -> None:
    event = await catalog.create()
    path = f"events/{event}/seats"
    seat = (await add(catalog, event, ["A"])).json()["items"][0]["id"]
    now = datetime.now(UTC)
    async with catalog.case.sessions.begin() as db:
        uid = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        claim_row = Reservation(
            seat_id=UUID(seat),
            user_id=uid,
            held_at=now - timedelta(hours=1),
            expires_at=now - timedelta(minutes=1),
        )
        db.add(claim_row)
    assert (await catalog.case.client.get(path)).json()["items"][0]["state"] == "HELD"
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(Reservation)
            .where(Reservation.id == claim_row.id)
            .values(status="EXPIRED")
        )
    assert (await catalog.case.client.get(path)).json()["items"][0][
        "state"
    ] == "AVAILABLE"
    assert (await edit(catalog, event, seat)).status_code == 200


async def test_full_batch_paginates_without_omissions(catalog: Catalog) -> None:
    event = await catalog.create()
    labels = [f"B-{i:03d}" for i in range(500)]
    assert (await add(catalog, event, labels)).status_code == 201
    found = []
    params = {"limit": "200"}
    for _ in range(3):
        page = await catalog.case.client.get(f"events/{event}/seats", params=params)
        body = page.json()
        found.extend(item["label"] for item in body["items"])
        if body["next_after"] is None:
            break
        params["after"] = body["next_after"]
    assert body["next_after"] is None and found == labels
