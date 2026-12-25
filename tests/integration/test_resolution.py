"""Check committed state, ownership, seat reuse and deadline handling."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from slotguard.db.inventory import User
from slotguard.db.reservations import Reservation
from slotguard.repositories import reservations
from slotguard.services.reservations import _finish_held

from .catalog_helpers import Catalog

pytestmark = [pytest.mark.integration, pytest.mark.services]


@pytest.mark.parametrize(
    ("action", "status", "opposite", "seat_state"),
    [
        ("confirm", "CONFIRMED", "cancel", "CONFIRMED"),
        ("cancel", "CANCELLED", "confirm", "AVAILABLE"),
    ],
)
async def test_terminal_state_and_replay(
    catalog: Catalog,
    target: dict[str, str],
    held: str,
    action: str,
    status: str,
    opposite: str,
    seat_state: str,
) -> None:
    c = catalog.case
    url = f"reservations/{held}"
    result = await c.client.post(f"{url}/{action}", headers=catalog.headers)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    body = result.json()
    assert body["id"] == held and body["status"] == status
    assert datetime.fromisoformat(body["resolved_at"]) < datetime.fromisoformat(
        body["expires_at"]
    )
    async with c.sessions() as db:
        row = await db.get(Reservation, UUID(held))
        assert row.status == status and row.resolved_at == datetime.fromisoformat(
            body["resolved_at"]
        )
    repeat = await c.client.post(f"{url}/{action}", headers=catalog.headers)
    assert repeat.status_code == 200 and repeat.json() == body
    rejected = await c.client.post(f"{url}/{opposite}", headers=catalog.headers)
    assert (
        rejected.status_code == 409
        and rejected.json()["code"] == "reservation_resolved"
    )
    page = await c.client.get(f"events/{target['event_id']}/seats")
    assert page.json()["items"][0]["state"] == seat_state
    replacement = await c.client.post(
        "reservations", headers=catalog.headers, json=target
    )
    if action == "cancel":
        assert replacement.status_code == 201 and replacement.json()["id"] != held
        again = await c.client.post(f"{url}/cancel", headers=catalog.headers)
        assert again.json() == body
        async with c.sessions() as db:
            assert (
                await db.get(Reservation, UUID(replacement.json()["id"]))
            ).status == "HELD"
    else:
        assert (
            replacement.status_code == 409
            and replacement.json()["code"] == "seat_taken"
        )
    assert (await c.client.get(url, headers=catalog.headers)).json() == body


@pytest.mark.parametrize("action", ["confirm", "cancel"])
async def test_only_owner_can_resolve(catalog: Catalog, held: str, action: str) -> None:
    c = catalog.case
    path = f"reservations/{held}/{action}"
    assert (await c.client.post(path)).status_code == 401
    credentials = {**c.credentials, "email": f"other-{uuid4().hex}@example.com"}
    try:
        assert (
            await c.client.post("auth/register", json=credentials)
        ).status_code == 201
        login = await c.client.post("auth/login", json=credentials)
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        async with c.sessions.begin() as db:
            await db.execute(
                update(User)
                .where(User.email == credentials["email"])
                .values(role="ADMIN")
            )
        denied = await c.client.post(path, headers=headers)
        missing = await c.client.post(
            f"reservations/{uuid4()}/{action}", headers=headers
        )
        assert missing.status_code == denied.status_code == 404
        assert denied.json() == missing.json()
    finally:
        async with c.sessions.begin() as db:
            await db.execute(delete(User).where(User.email == credentials["email"]))
    assert (
        await c.client.post("auth/logout", headers=catalog.headers)
    ).status_code == 204
    assert (await c.client.post(path, headers=catalog.headers)).status_code == 401
    async with c.sessions() as db:
        assert (await db.get(Reservation, UUID(held))).status == "HELD"


@pytest.fixture
async def overdue(catalog: Catalog, target: dict[str, str]) -> UUID:
    async with catalog.case.sessions.begin() as db:
        owner = await db.scalar(select(User.id).where(User.email == catalog.case.email))
        row = Reservation(
            user_id=owner,
            seat_id=UUID(target["seat_id"]),
            held_at=func.clock_timestamp() - timedelta(minutes=5),
            expires_at=func.clock_timestamp() - timedelta(minutes=1),
        )
        db.add(row)
        await db.flush()
        return row.id


@pytest.mark.parametrize("action", ["confirm", "cancel"])
async def test_expiration_commits_despite_conflict(
    catalog: Catalog, overdue: UUID, target: dict[str, str], action: str
) -> None:
    c = catalog.case
    for _ in range(2):
        r = await c.client.post(
            f"reservations/{overdue}/{action}", headers=catalog.headers
        )
        assert r.status_code == 409 and r.json()["code"] == "hold_expired"
    async with c.sessions() as db:
        row = await db.get(Reservation, overdue)
        assert row.status == "EXPIRED" and row.resolved_at >= row.expires_at
    assert (
        await c.client.post("reservations", headers=catalog.headers, json=target)
    ).status_code == 201


async def test_deadline_crossed_between_sample_and_trigger(
    catalog: Catalog, overdue: UUID
) -> None:
    # A pre-deadline sample on an already due row forces the real PostgreSQL
    # trigger to reject confirmation without relying on scheduler timing.
    async with catalog.case.sessions.begin() as db:
        row = await db.get(Reservation, overdue, with_for_update=True)
        result = await _finish_held(db, row, "CONFIRMED", row.held_at)
        assert result.status == "EXPIRED" and result.resolved_at >= result.expires_at
    async with catalog.case.sessions() as db:
        assert (await db.get(Reservation, overdue)).status == "EXPIRED"


async def test_rollback_after_update(
    catalog: Catalog, held: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = reservations.finish

    async def fail_after_write(*args):
        assert (await real(*args)).status == "CONFIRMED"
        raise RuntimeError("fail before commit")

    monkeypatch.setattr(reservations, "finish", fail_after_write)
    with pytest.raises(RuntimeError, match="fail before commit"):
        await catalog.case.client.post(
            f"reservations/{held}/confirm", headers=catalog.headers
        )
    async with catalog.case.sessions() as db:
        row = await db.get(Reservation, UUID(held))
        assert row.status == "HELD" and row.resolved_at is None


async def test_unrelated_constraint_error_propagates(
    catalog: Catalog, held: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def invalid(db, row, status):
        await db.execute(
            update(Reservation).where(Reservation.id == row.id).values(user_id=uuid4())
        )

    monkeypatch.setattr(reservations, "finish", invalid)
    with pytest.raises(IntegrityError, match="immutable hold fields"):
        await catalog.case.client.post(
            f"reservations/{held}/cancel", headers=catalog.headers
        )
