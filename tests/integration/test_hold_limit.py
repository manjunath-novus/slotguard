"""Verify account budgets with real Redis, PostgreSQL and overlapping HTTP calls."""

import asyncio
from collections import Counter
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as PoolTimeout

from slotguard.core.config import Settings
from slotguard.core.errors import AppError
from slotguard.db.idempotency import IdempotencyRecord
from slotguard.db.inventory import User
from slotguard.db.reservations import Reservation
from slotguard.db.session import open_resources
from slotguard.services.rate_limit import HoldLimiter

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def identity(catalog: Catalog) -> UUID:
    async with catalog.case.sessions() as db:
        return (
            await db.scalars(select(User.id).where(User.email == catalog.case.email))
        ).one()


@pytest.mark.concurrency
async def test_two_pools_share_one_atomic_budget(catalog: Catalog) -> None:
    settings = Settings(
        hold_rate_limit=5, hold_rate_window_seconds=60, redis_operation_timeout_ms=1000
    )
    owner = await identity(catalog)
    async with open_resources(settings) as second:
        budgets = [
            HoldLimiter(client, settings)
            for client in (catalog.case.limiter.redis, second.cache)
        ]
        gate = asyncio.Barrier(20)

        async def attempt(i: int) -> int:
            await gate.wait()
            try:
                await budgets[i % 2].admit(owner)
                return 200
            except AppError as err:
                assert err.problem.code == "hold_rate_limited"
                return err.status

        results = await asyncio.gather(*(attempt(i) for i in range(20)))
        assert Counter(results) == {200: 5, 429: 15}
        assert await second.cache.get(budgets[0].key(owner)) == "5"
        await budgets[1].admit(uuid4())


@pytest.mark.concurrency
async def test_concurrent_duplicate_requests_share_budget(
    catalog: Catalog, target: dict[str, str]
) -> None:
    case = catalog.case
    case.limiter.limit = 4
    case.limiter.timeout = 1
    key = str(uuid4())
    headers = {**catalog.headers, "Idempotency-Key": key}
    gate = asyncio.Barrier(12)

    async def attempt():
        await gate.wait()
        return await case.client.post("reservations", headers=headers, json=target)

    replies = await asyncio.gather(*(attempt() for _ in range(12)))
    assert Counter(r.status_code for r in replies) == {201: 4, 429: 8}
    accepted = [r for r in replies if r.status_code == 201]
    assert len({r.json()["id"] for r in accepted}) == 1
    assert sum(r.headers.get("Idempotency-Replayed") == "true" for r in accepted) == 3
    async with case.sessions() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(Reservation)
                .where(Reservation.seat_id == UUID(target["seat_id"]))
            )
            == 1
        )


async def test_new_session_does_not_reset_limit_and_window_recovers(
    catalog: Catalog, target: dict[str, str]
) -> None:
    case = catalog.case
    case.limiter.limit = 1
    client = case.client
    owner = await identity(catalog)
    counter = case.limiter.key(owner)
    login = await client.post("auth/login", json=case.credentials)
    other = {"Authorization": "Bearer " + login.json()["access_token"]}
    key = str(uuid4())
    first = await client.post(
        "reservations", json=target, headers={**catalog.headers, "Idempotency-Key": key}
    )
    assert first.status_code == 201
    redis = case.limiter.redis
    ttl = await redis.pttl(counter)
    blocked_key = str(uuid4())
    blocked = await client.post(
        "reservations", json=target, headers={**other, "Idempotency-Key": blocked_key}
    )
    assert blocked.status_code == 429 and blocked.json()["code"] == "hold_rate_limited"
    assert blocked.headers["cache-control"] == "no-store"
    assert 1 <= int(blocked.headers["retry-after"]) <= 60
    assert 0 < await redis.pttl(counter) <= ttl
    assert await redis.get(counter) == "1"
    async with case.sessions() as db:
        assert (
            await db.scalar(
                select(IdempotencyRecord.key).where(
                    IdempotencyRecord.key == blocked_key
                )
            )
            is None
        )
    await redis.pexpire(counter, 1)
    async with asyncio.timeout(3):
        while await redis.exists(counter):
            await asyncio.sleep(0.01)
    replay = await client.post(
        "reservations", json=target, headers={**other, "Idempotency-Key": key}
    )
    assert (
        replay.headers["Idempotency-Replayed"] == "true"
        and replay.json() == first.json()
    )
    # The exhausted hold budget never prevents releasing a reservation.
    cancelled = await client.post(
        f"reservations/{first.json()['id']}/cancel", headers=other
    )
    assert cancelled.status_code == 200


async def test_outage_preserves_replay_and_seat_conflict(
    catalog: Catalog,
    target: dict[str, str],
    unused_tcp_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = catalog.case
    case.limiter.limit = 1
    async with Redis(host="127.0.0.1", port=unused_tcp_port) as offline:
        monkeypatch.setattr(case.limiter, "redis", offline)
        monkeypatch.setattr(case.cache, "redis", offline)
        headers = {**catalog.headers, "Idempotency-Key": str(uuid4())}
        post = case.client.post
        first = await post("reservations", json=target, headers=headers)
        again = await post("reservations", json=target, headers=headers)
        conflict = await post("reservations", json=target, headers=catalog.headers)
        assert first.status_code == again.status_code == 201
        assert (
            first.json() == again.json()
            and again.headers["Idempotency-Replayed"] == "true"
        )
        assert conflict.status_code == 409 and conflict.json()["code"] == "seat_taken"


async def test_logout_between_admission_and_write(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    case = catalog.case
    admit = case.limiter.admit

    async def logout(owner: UUID) -> None:
        await admit(owner)
        response = await case.client.post("auth/logout", headers=catalog.headers)
        assert response.status_code == 204

    monkeypatch.setattr(case.limiter, "admit", logout)
    response = await case.client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert response.status_code == 401
    async with case.sessions() as db:
        assert (
            await db.scalar(
                select(Reservation.id).where(
                    Reservation.seat_id == UUID(target["seat_id"])
                )
            )
            is None
        )


async def test_disabled_and_unauthorized(
    catalog: Catalog, target: dict[str, str]
) -> None:
    case = catalog.case
    key = case.limiter.key(await identity(catalog))
    assert (await case.client.post("reservations", json=target)).status_code == 401
    case.limiter.limit = 0
    assert (
        await case.client.post("reservations", json=target, headers=catalog.headers)
    ).status_code == 201
    assert await case.limiter.redis.exists(key) == 0


@pytest.mark.parametrize("error_type", [TimeoutError, PoolTimeout])
async def test_admission_database_timeout_maps_to_503(
    catalog: Catalog,
    target: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[Exception],
) -> None:
    from slotguard.services import rate_limit

    async def exhausted(*args):
        raise error_type("synthetic database timeout")

    monkeypatch.setattr(rate_limit, "authenticate", exhausted)
    response = await catalog.case.client.post(
        "reservations", headers=catalog.headers, json=target
    )
    assert response.status_code == 503 and response.json()["code"] == "reservation_busy"
    assert "retry-after" not in response.headers


async def test_write_connection_timeout_maps_to_503(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from slotguard.services import reservations as reservation_service

    async def timed_out(*args):
        raise TimeoutError("synthetic connection timeout")

    monkeypatch.setattr(reservation_service.access, "lock_session", timed_out)
    response = await catalog.case.client.post(
        "reservations", headers=catalog.headers, json=target
    )
    assert response.status_code == 503
    assert response.json()["code"] == "reservation_busy"
    assert "retry-after" not in response.headers
