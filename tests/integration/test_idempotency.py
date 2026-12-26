"""PostgreSQL-backed replay and conflict behavior for idempotent hold creation."""

import asyncio
from collections import Counter
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, func, select, update

from slotguard.db.idempotency import IdempotencyRecord
from slotguard.db.inventory import User
from slotguard.db.reservations import Reservation
from slotguard.repositories import access, reservations

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def test_repeated_hold_replays_committed_response(
    catalog: Catalog, target: dict[str, str]
) -> None:
    headers = {**catalog.headers, "Idempotency-Key": f"hold-{uuid4()}"}
    first = await catalog.case.client.post("reservations", headers=headers, json=target)
    replay = await catalog.case.client.post(
        "reservations", headers=headers, json=target
    )

    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert first.headers.get("Idempotency-Replayed") is None
    assert replay.headers["Idempotency-Replayed"] == "true"
    async with catalog.case.sessions() as db:
        rows = (
            await db.scalars(
                select(Reservation).where(Reservation.seat_id == target["seat_id"])
            )
        ).all()
        records = (
            await db.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.key == headers["Idempotency-Key"]
                )
            )
        ).all()
    assert len(rows) == len(records) == 1
    assert records[0].response_body == first.json()


@pytest.mark.concurrency
async def test_concurrent_retries_create_one_hold_and_replay_one_result(
    catalog: Catalog, target: dict[str, str]
) -> None:
    count = 16
    key = f"parallel-{uuid4()}"
    headers = {**catalog.headers, "Idempotency-Key": key}
    barrier = asyncio.Barrier(count)

    async def send() -> httpx.Response:
        await barrier.wait()
        return await catalog.case.client.post(
            "reservations", headers=headers, json=target
        )

    async with asyncio.timeout(20), asyncio.TaskGroup() as group:
        tasks = [group.create_task(send()) for _ in range(count)]
    replies = [task.result() for task in tasks]
    assert Counter(reply.status_code for reply in replies) == Counter({201: count})
    assert all(reply.json() == replies[0].json() for reply in replies)
    assert Counter(
        reply.headers.get("Idempotency-Replayed") for reply in replies
    ) == Counter({None: 1, "true": count - 1})
    async with catalog.case.sessions() as db:
        rows = (
            await db.scalars(
                select(Reservation).where(Reservation.seat_id == target["seat_id"])
            )
        ).all()
    assert len(rows) == 1 and str(rows[0].id) == replies[0].json()["id"]


async def test_key_cannot_be_reused_for_a_different_payload(
    catalog: Catalog, target: dict[str, str]
) -> None:
    headers = {**catalog.headers, "Idempotency-Key": f"mismatch-{uuid4()}"}
    first = await catalog.case.client.post("reservations", headers=headers, json=target)
    changed = await catalog.case.client.post(
        "reservations",
        headers=headers,
        json={**target, "event_id": str(uuid4())},
    )
    assert first.status_code == 201
    assert changed.status_code == 409
    assert changed.json()["code"] == "idempotency_key_reused"


async def test_failed_hold_does_not_consume_idempotency_key(
    catalog: Catalog, target: dict[str, str]
) -> None:
    headers = {**catalog.headers, "Idempotency-Key": f"retry-failure-{uuid4()}"}
    missing = await catalog.case.client.post(
        "reservations", headers=headers, json={**target, "event_id": str(uuid4())}
    )
    recovered = await catalog.case.client.post(
        "reservations", headers=headers, json=target
    )
    assert missing.status_code == 404
    assert recovered.status_code == 201


async def test_expired_key_can_be_used_for_a_new_hold(
    catalog: Catalog, target: dict[str, str]
) -> None:
    key = f"expires-{uuid4()}"
    headers = {**catalog.headers, "Idempotency-Key": key}
    original = await catalog.case.client.post(
        "reservations", headers=headers, json=target
    )
    assert original.status_code == 201
    cancelled = await catalog.case.client.post(
        f"reservations/{original.json()['id']}/cancel", headers=catalog.headers
    )
    assert cancelled.status_code == 200
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.key == key)
            .values(
                created_at=func.clock_timestamp() - timedelta(days=2),
                expires_at=func.clock_timestamp() - timedelta(days=1),
            )
        )

    replacement = await catalog.case.client.post(
        "reservations", headers=headers, json=target
    )
    assert replacement.status_code == 201
    assert replacement.json()["id"] != original.json()["id"]
    assert replacement.headers.get("Idempotency-Replayed") is None
    async with catalog.case.sessions() as db:
        records = (
            await db.scalars(
                select(IdempotencyRecord).where(IdempotencyRecord.key == key)
            )
        ).all()
    assert len(records) == 1 and records[0].response_body == replacement.json()


async def test_idempotency_key_is_scoped_to_authenticated_user(
    catalog: Catalog, target: dict[str, str]
) -> None:
    other = {**catalog.case.credentials, "email": f"other-{uuid4().hex}@example.com"}
    key = f"user-scope-{uuid4()}"
    await catalog.role("ADMIN")
    seats = await catalog.case.client.post(
        f"admin/events/{target['event_id']}/seats",
        headers=catalog.headers,
        json={"labels": ["B"]},
    )
    assert seats.status_code == 201
    await catalog.role("USER")
    first_headers = {**catalog.headers, "Idempotency-Key": key}
    first = await catalog.case.client.post(
        "reservations", headers=first_headers, json=target
    )
    assert first.status_code == 201
    try:
        assert (
            await catalog.case.client.post("auth/register", json=other)
        ).status_code == 201
        login = await catalog.case.client.post("auth/login", json=other)
        headers = {
            "Authorization": "Bearer " + login.json()["access_token"],
            "Idempotency-Key": key,
        }
        response = await catalog.case.client.post(
            "reservations",
            headers=headers,
            json={
                "event_id": target["event_id"],
                "seat_id": seats.json()["items"][0]["id"],
            },
        )
        assert response.status_code == 201
    finally:
        async with catalog.case.sessions.begin() as db:
            user = await db.scalar(select(User).where(User.email == other["email"]))
            if user is not None:
                await db.execute(
                    delete(Reservation).where(Reservation.user_id == user.id)
                )
                await db.delete(user)


async def test_replay_preserves_snapshot_after_cancel(
    catalog: Catalog, target: dict[str, str]
) -> None:
    client = catalog.case.client
    headers = {**catalog.headers, "Idempotency-Key": str(uuid4())}
    first = await client.post("reservations", json=target, headers=headers)
    assert first.status_code == 201
    path = f"reservations/{first.json()['id']}"
    cancelled = await client.post(path + "/cancel", headers=catalog.headers)
    assert cancelled.status_code == 200
    replay = await client.post("reservations", json=target, headers=headers)
    assert replay.status_code == 201 and replay.json() == first.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    current = await client.get(path, headers=catalog.headers)
    assert current.json()["status"] == "CANCELLED"
    replacement = await client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert replacement.status_code == 201
    assert replacement.json()["id"] != first.json()["id"]


async def test_rollback_after_response_flush(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    key = str(uuid4())
    headers = {**catalog.headers, "Idempotency-Key": key}
    post = catalog.case.client.post
    complete = reservations.complete_idempotency

    async def fail_after_flush(db, record, body):
        await complete(db, record, body)
        raise RuntimeError("fail before commit")

    with monkeypatch.context() as patch:
        patch.setattr(reservations, "complete_idempotency", fail_after_flush)
        with pytest.raises(RuntimeError, match="fail before commit"):
            await post("reservations", json=target, headers=headers)

    async with catalog.case.sessions() as db:
        assert (
            await db.scalar(
                select(IdempotencyRecord.key).where(IdempotencyRecord.key == key)
            )
            is None
        )
        assert (
            await db.scalar(
                select(Reservation.id).where(
                    Reservation.seat_id == UUID(target["seat_id"])
                )
            )
            is None
        )
    retry = await post("reservations", json=target, headers=headers)
    assert retry.status_code == 201 and "Idempotency-Replayed" not in retry.headers


async def test_replay_rechecks_session_deadline(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = {**catalog.headers, "Idempotency-Key": str(uuid4())}
    post = catalog.case.client.post
    first = await post("reservations", headers=headers, json=target)
    assert first.status_code == 201
    lock = access.lock_session

    async def session_at_deadline(db, digest):
        # Simulate a deadline crossed after admission without a timing-sensitive sleep.
        session = await lock(db, digest)
        assert session is not None
        return session[0], await db.scalar(select(func.clock_timestamp()))

    monkeypatch.setattr(access, "lock_session", session_at_deadline)
    denied = await post("reservations", headers=headers, json=target)
    assert denied.status_code == 401
    assert "Idempotency-Replayed" not in denied.headers
    assert first.json()["id"] not in denied.text
