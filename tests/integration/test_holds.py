"""Test actual API transactions against PostgreSQL and inspect committed rows."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.config import Settings
from slotguard.db.inventory import Event, Seat, User
from slotguard.db.reservations import Reservation
from slotguard.repositories import reservations

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def test_hold_is_visible_after_commit(
    catalog: Catalog, target: dict[str, str]
) -> None:
    c = catalog.case
    response = await c.client.post("reservations", headers=catalog.headers, json=target)
    assert response.status_code == 201, response.text
    body = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert body["status"] == "HELD" and body["resolved_at"] is None
    assert "user_id" not in body and body["seat_id"] == target["seat_id"]
    async with c.sessions() as db:
        row = await db.get(Reservation, UUID(body["id"]))
        assert row.user_id == await db.scalar(
            select(User.id).where(User.email == c.email)
        )
        assert row.expires_at - row.held_at == timedelta(
            seconds=Settings().hold_ttl_seconds
        )
    detail = await c.client.get("reservations/" + body["id"], headers=catalog.headers)
    assert detail.status_code == 200 and detail.json() == body
    assert detail.headers["cache-control"] == "no-store"
    public = await c.client.get(f"events/{target['event_id']}/seats")
    assert public.json()["items"][0]["state"] == "HELD"
    assert body["id"] not in public.text


async def test_auth_and_owner_isolation(
    catalog: Catalog, target: dict[str, str]
) -> None:
    c = catalog.case
    post = c.client.post
    assert (await post("reservations", json=target)).status_code == 401
    spoof = await post(
        "reservations",
        json={**target, "user_id": str(uuid4())},
        headers=catalog.headers,
    )
    assert spoof.status_code == 422
    held = await post("reservations", json=target, headers=catalog.headers)
    path = "reservations/" + held.json()["id"]
    assert (await c.client.get(path)).status_code == 401
    other = {**c.credentials, "email": f"second-{uuid4().hex}@example.com"}
    try:
        assert (await post("auth/register", json=other)).status_code == 201
        login = await post("auth/login", json=other)
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        denied = await c.client.get(path, headers=headers)
        missing = await c.client.get("reservations/" + str(uuid4()), headers=headers)
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json()
    finally:
        async with c.sessions.begin() as db:
            await db.execute(delete(User).where(User.email == other["email"]))
    assert (await post("auth/logout", headers=catalog.headers)).status_code == 204
    assert (await c.client.get(path, headers=catalog.headers)).status_code == 401
    assert (
        await post("reservations", json=target, headers=catalog.headers)
    ).status_code == 401


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("missing", 404, "event_not_found"),
        ("wrong", 404, "seat_not_found"),
        ("disabled", 409, "seat_disabled"),
        ("started", 409, "event_started"),
    ],
)
async def test_invalid_inventory(
    catalog: Catalog, target: dict[str, str], case: str, status: int, code: str
) -> None:
    seat = UUID(target["seat_id"])
    if case == "missing":
        target["event_id"] = str(uuid4())
    if case == "wrong":
        await catalog.role("ADMIN")
        target["event_id"] = await catalog.create()
    async with catalog.case.sessions.begin() as db:
        if case == "disabled":
            await db.execute(
                update(Seat).where(Seat.id == seat).values(is_enabled=False)
            )
        if case == "started":
            await db.execute(
                update(Event)
                .where(Event.id == UUID(target["event_id"]))
                .values(starts_at=func.clock_timestamp() - timedelta(days=1))
            )
    r = await catalog.case.client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert (r.status_code, r.json()["code"]) == (status, code)
    async with catalog.case.sessions() as db:
        assert (
            await db.scalar(select(Reservation.id).where(Reservation.seat_id == seat))
            is None
        )


@pytest.mark.parametrize("status", ["HELD", "CONFIRMED"])
async def test_busy_seat(
    catalog: Catalog,
    target: dict[str, str],
    status: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with catalog.case.sessions.begin() as db:
        owner = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        row = Reservation(
            seat_id=UUID(target["seat_id"]),
            user_id=owner,
            expires_at=func.clock_timestamp() + timedelta(hours=1),
        )
        db.add(row)
        await db.flush()
        row.status = status

    async def unexpected_write(*args: object) -> None:
        raise AssertionError("A live claim should skip both write attempts")

    monkeypatch.setattr(reservations, "claim", unexpected_write)
    monkeypatch.setattr(reservations, "expire_due", unexpected_write)
    r = await catalog.case.client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert r.status_code == 409 and r.json()["code"] == "seat_taken"


async def test_index_rejects_duplicate_even_if_lookup_misses(
    catalog: Catalog, target: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    post = catalog.case.client.post
    first = await post("reservations", json=target, headers=catalog.headers)
    assert first.status_code == 201

    async def miss(db: AsyncSession, seat_id: UUID) -> tuple[datetime, None, None]:
        assert seat_id == UUID(target["seat_id"])
        now = (await db.execute(select(func.clock_timestamp()))).scalar_one()
        return now, None, None

    monkeypatch.setattr(reservations, "active_claim", miss)
    retry = await post("reservations", json=target, headers=catalog.headers)
    assert retry.status_code == 409 and retry.json()["code"] == "seat_taken"
    async with catalog.case.sessions() as db:
        ids = await db.scalars(
            select(Reservation.id).where(Reservation.seat_id == UUID(target["seat_id"]))
        )
        assert ids.all() == [UUID(first.json()["id"])]


async def test_deadline_capped_at_show(
    catalog: Catalog, target: dict[str, str]
) -> None:
    start = datetime.now(UTC) + timedelta(minutes=2)
    async with catalog.case.sessions.begin() as db:
        await db.execute(
            update(Event)
            .where(Event.id == UUID(target["event_id"]))
            .values(starts_at=start)
        )
    from slotguard.schemas.reservations import HoldRequest
    from slotguard.services.reservations import hold

    async with catalog.case.sessions() as db:
        view, replayed = await hold(
            db,
            catalog.headers["Authorization"].split()[1],
            HoldRequest.model_validate(target),
            300,
            catalog.case.cache,
        )
        assert view.expires_at == start
        assert not replayed


@pytest.mark.parametrize("fail", [False, True], ids=["reclaim", "rollback"])
async def test_reclaim_overdue_hold(
    catalog: Catalog,
    target: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    fail: bool,
) -> None:
    seat = UUID(target["seat_id"])
    async with catalog.case.sessions.begin() as db:
        owner = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        old = Reservation(
            seat_id=seat,
            user_id=owner,
            held_at=func.clock_timestamp() - timedelta(hours=1),
            expires_at=func.clock_timestamp() - timedelta(minutes=1),
        )
        db.add(old)
    if fail:
        real = reservations.claim

        async def abort(*args):
            assert await real(*args) is not None
            raise RuntimeError("injected before commit")

        monkeypatch.setattr(reservations, "claim", abort)
        with pytest.raises(RuntimeError, match="injected before commit"):
            await catalog.case.client.post(
                "reservations", json=target, headers=catalog.headers
            )
    else:
        response = await catalog.case.client.post(
            "reservations", json=target, headers=catalog.headers
        )
        assert response.status_code == 201
        assert response.json()["id"] != str(old.id)
    async with catalog.case.sessions() as db:
        rows = (
            await db.scalars(
                select(Reservation)
                .where(Reservation.seat_id == seat)
                .order_by(Reservation.held_at)
            )
        ).all()
        assert rows[0].id == old.id
        assert [r.status for r in rows] == (["HELD"] if fail else ["EXPIRED", "HELD"])
        assert (rows[0].resolved_at is None) == fail


@pytest.mark.concurrency
async def test_contended_lock_times_out_cleanly(
    catalog: Catalog, target: dict[str, str]
) -> None:
    async with catalog.case.sessions.begin() as db:
        await db.get(Seat, UUID(target["seat_id"]), with_for_update=True)
        r = await catalog.case.client.post(
            "reservations", json=target, headers=catalog.headers
        )
        assert r.status_code == 503 and r.json()["code"] == "reservation_busy"
    retry = await catalog.case.client.post(
        "reservations", json=target, headers=catalog.headers
    )
    assert retry.status_code == 201
