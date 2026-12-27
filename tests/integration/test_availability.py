"""Check PostgreSQL snapshots, real Redis expiry and competing fills."""

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select, update

from slotguard.db.inventory import Event, User
from slotguard.db.reservations import Reservation

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


def route(target: dict[str, str]) -> str:
    return f"events/{target['event_id']}/availability"


async def test_empty_event_and_admin_changes(catalog: Catalog) -> None:
    client = catalog.case.client
    event = await catalog.create()
    path = f"events/{event}/availability"
    empty = await client.get(path)
    assert empty.json()["total"] == 0
    assert (await client.get(path)).headers["X-Availability-Cache"] == "HIT"
    admin = f"admin/events/{event}/seats"
    result = await client.post(
        admin, headers=catalog.headers, json={"labels": ["A", "B"]}
    )
    seat = result.json()["items"][0]["id"]
    page = await client.get(path)
    assert page.headers["X-Availability-Cache"] == "MISS"
    assert page.json()["available"] == 2
    response = await client.patch(
        f"{admin}/{seat}",
        headers=catalog.headers,
        json={"is_enabled": False, "expected_version": 1},
    )
    assert response.status_code == 200
    body = (await client.get(path)).json()
    assert (body["available"], body["disabled"]) == (1, 1)
    assert set(body) == {
        "event_id",
        "as_of",
        "total",
        "available",
        "held",
        "confirmed",
        "disabled",
    }
    # A rejected overlapping batch rolls back and leaves the cached version in place.
    assert (
        await client.post(admin, headers=catalog.headers, json={"labels": ["A", "C"]})
    ).status_code == 409
    again = await client.get(path)
    assert again.headers["X-Availability-Cache"] == "HIT" and again.json() == body


@pytest.mark.parametrize("action", ["confirm", "cancel"])
async def test_lifecycle_and_replays(
    catalog: Catalog, target: dict[str, str], action: str
) -> None:
    client = catalog.case.client
    path = route(target)
    original = await client.get(path)
    assert original.json()["available"] == 1
    assert original.headers["cache-control"] == "no-store"
    headers = {**catalog.headers, "Idempotency-Key": str(uuid4())}
    result = await client.post("reservations", json=target, headers=headers)
    assert result.status_code == 201
    occupied = await client.get(path)
    assert occupied.headers["X-Availability-Cache"] == "MISS"
    assert occupied.json()["held"] == 1
    replay = await client.post("reservations", json=target, headers=headers)
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert (await client.get(path)).headers["X-Availability-Cache"] == "HIT"
    resolved = await client.post(
        f"reservations/{result.json()['id']}/{action}", headers=catalog.headers
    )
    assert resolved.status_code == 200
    final = await client.get(path)
    assert final.headers["X-Availability-Cache"] == "MISS"
    assert final.json()["held"] == 0
    assert final.json()["available" if action == "cancel" else "confirmed"] == 1


@pytest.mark.concurrency
async def test_delayed_fill_cannot_restore_stale_counts(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = catalog.case.cache
    cache.ttl = 20
    client = catalog.case.client
    path = route(target)
    publish = cache.publish
    paused = asyncio.Event()
    resume = asyncio.Event()

    async def slow(data, token):
        if not paused.is_set():
            paused.set()
            await resume.wait()
        return await publish(data, token)

    monkeypatch.setattr(cache, "publish", slow)
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        old = tasks.create_task(client.get(path))
        await paused.wait()
        assert (await client.get(path)).headers["X-Availability-Cache"] == "BYPASS"
        result = await client.post("reservations", headers=catalog.headers, json=target)
        assert result.status_code == 201
        current = await client.get(path)
        assert current.headers["X-Availability-Cache"] == "MISS"
        assert current.json()["held"] == 1
        resume.set()
    assert old.result().headers["X-Availability-Cache"] == "BYPASS"
    assert old.result().json()["available"] == 1
    fresh = await client.get(path)
    assert (
        fresh.headers["X-Availability-Cache"] == "HIT"
        and fresh.json() == current.json()
    )


async def test_expired_entry_and_invalid_data(
    catalog: Catalog, target: dict[str, str]
) -> None:
    cache = catalog.case.cache
    redis = cache.redis
    client = catalog.case.client
    path = route(target)
    key = cache.key(UUID(target["event_id"]))
    first = await client.get(path)
    assert first.headers["X-Availability-Cache"] == "MISS"
    assert 0 < await redis.pttl(key) <= cache.ttl * 1000
    assert (await client.get(path)).headers["X-Availability-Cache"] == "HIT"
    await redis.pexpire(key, 1)
    async with asyncio.timeout(3):
        while await redis.exists(key):
            await asyncio.sleep(0.01)
    assert (await client.get(path)).headers["X-Availability-Cache"] == "MISS"
    for bad in ["bad-data", first.text.replace(target["event_id"], str(uuid4()))]:
        await redis.set(key, bad, ex=3)
        result = await client.get(path)
        assert result.headers["X-Availability-Cache"] == "BYPASS"
        assert result.json()["event_id"] == target["event_id"]
    cache.ttl = 0
    assert (await client.get(path)).headers["X-Availability-Cache"] == "BYPASS"


async def test_overdue_and_start_deadlines(
    catalog: Catalog, target: dict[str, str]
) -> None:
    client = catalog.case.client
    path = route(target)
    assert (await client.get(f"events/{uuid4()}/availability")).status_code == 404
    async with catalog.case.sessions.begin() as db:
        owner = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        row = Reservation(
            user_id=owner,
            seat_id=UUID(target["seat_id"]),
            held_at=func.now() - timedelta(minutes=3),
            expires_at=func.now() - timedelta(minutes=1),
        )
        db.add(row)
    overdue = await client.get(path)
    assert (
        overdue.headers["X-Availability-Cache"] == "BYPASS"
        and overdue.json()["held"] == 1
    )
    # Simulate just this row's worker transition, without sweeping developer data.
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(Reservation).where(Reservation.id == row.id).values(status="EXPIRED")
        )
    assert (await client.get(path)).json()["available"] == 1
    event = UUID(target["event_id"])
    await catalog.case.cache.invalidate(event)
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(Event)
            .where(Event.id == event)
            .values(starts_at=func.now() - timedelta(minutes=1))
        )
    assert (await client.get(path)).status_code == 409


async def test_unreachable_redis_preserves_booking(
    catalog: Catalog,
    target: dict[str, str],
    unused_tcp_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with Redis(host="127.0.0.1", port=unused_tcp_port) as offline:
        monkeypatch.setattr(catalog.case.cache, "redis", offline)
        client = catalog.case.client
        async with asyncio.timeout(8):
            first = await client.get(route(target))
            assert first.headers["X-Availability-Cache"] == "BYPASS"
            assert first.json()["available"] == 1
            result = await client.post(
                "reservations", headers=catalog.headers, json=target
            )
            assert result.status_code == 201
            assert (await client.get(route(target))).json()["held"] == 1
            duplicate = await client.post(
                "reservations", headers=catalog.headers, json=target
            )
            assert (
                duplicate.status_code == 409
                and duplicate.json()["code"] == "seat_taken"
            )


async def test_failed_invalidation_never_grants_a_seat(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Force a missed DEL. Only the advisory count can be stale."""
    cache = catalog.case.cache
    cache.ttl = 15
    client = catalog.case.client
    path = route(target)
    assert (await client.get(path)).json()["available"] == 1

    async def slow_delete(key):
        await asyncio.sleep(30)

    monkeypatch.setattr(cache.redis, "delete", slow_delete)
    created = await client.post("reservations", headers=catalog.headers, json=target)
    assert created.status_code == 201
    stale = await client.get(path)
    assert (
        stale.headers["X-Availability-Cache"] == "HIT"
        and stale.json()["available"] == 1
    )
    denied = await client.post("reservations", headers=catalog.headers, json=target)
    assert denied.status_code == 409 and denied.json()["code"] == "seat_taken"
    assert (await client.get(f"events/{target['event_id']}/seats")).json()["items"][0][
        "state"
    ] == "HELD"
    key = cache.key(UUID(target["event_id"]))
    await cache.redis.pexpire(key, 1)
    async with asyncio.timeout(3):
        while await cache.redis.exists(key):
            await asyncio.sleep(0.01)
    assert (await client.get(path)).json()["held"] == 1


async def test_failed_cache_fill_returns_database_result(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def timeout(*args):
        raise TimeoutError

    monkeypatch.setattr(catalog.case.cache.redis, "eval", timeout)
    result = await catalog.case.client.get(route(target))
    assert (
        result.status_code == 200 and result.headers["X-Availability-Cache"] == "BYPASS"
    )
    assert result.json()["available"] == 1
