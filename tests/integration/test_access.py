"""Exercise authentication using real PostgreSQL commits and the HTTP interface."""

import asyncio
import secrets
from datetime import timedelta
from hashlib import sha256

import pytest
from sqlalchemy import delete, func, select, update

from slotguard.db.access import AccessSession
from slotguard.db.inventory import User
from slotguard.repositories import access

from .auth_helpers import AuthCase

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def register(c: AuthCase) -> None:
    registered = await c.client.post("auth/register", json=c.credentials)
    assert registered.status_code == 201


async def sign_in(c: AuthCase) -> dict[str, str]:
    response = await c.client.post(
        "auth/login", json=c.credentials | {"email": c.email.upper()}
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in"}
    assert body["token_type"] == "bearer" and body["expires_in"] >= 60
    return {"Authorization": "Bearer " + body["access_token"]}


async def test_bad_credentials_same_response(auth_case: AuthCase) -> None:
    c = auth_case
    unknown = await c.client.post("auth/login", json=c.credentials)
    await register(c)
    wrong = await c.client.post(
        "auth/login", json=c.credentials | {"password": secrets.token_urlsafe(24)}
    )
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    assert wrong.headers["www-authenticate"] == "Bearer"
    assert c.email not in wrong.text and c.password not in wrong.text


async def test_session_digest_and_logout_isolation(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    first, second = await sign_in(c), await sign_in(c)
    assert first != second
    raw = first["Authorization"].split()[1]
    async with c.sessions() as db:
        stored = await db.get(AccessSession, sha256(raw.encode()).digest())
        assert stored and stored.expires_at > stored.created_at
        assert raw.encode() != stored.token_digest
    me = await c.client.get("auth/me", headers=first)
    assert me.status_code == 200 and me.json()["email"] == c.email
    assert set(me.json()) == {"id", "role", "email"}
    assert me.headers["cache-control"] == "no-store"
    assert (await c.client.post("auth/logout", headers=first)).status_code == 204
    assert (await c.client.get("auth/me", headers=first)).status_code == 401
    assert (await c.client.post("auth/logout", headers=first)).status_code == 401
    assert (await c.client.get("auth/me", headers=second)).status_code == 200


async def test_server_side_expiry_without_sleep(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    headers = await sign_in(c)
    async with c.sessions.begin() as db:
        await db.execute(
            update(AccessSession)
            .where(
                AccessSession.user_id
                == select(User.id).where(User.email == c.email).scalar_subquery()
            )
            .values(
                created_at=func.now() - timedelta(hours=2),
                expires_at=func.now() - timedelta(minutes=1),
            )
        )
    assert (await c.client.get("auth/me", headers=headers)).status_code == 401
    assert (
        await c.client.get("admin/inventory/summary", headers=headers)
    ).status_code == 401


async def test_admin_role_rechecked_per_request(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    headers = await sign_in(c)
    route = "admin/inventory/summary"
    assert (await c.client.get(route, headers=headers)).status_code == 403
    for role, code in [("ADMIN", 200), ("USER", 403)]:
        async with c.sessions.begin() as db:
            await db.execute(
                update(User).where(User.email == c.email).values(role=role)
            )
        result = await c.client.get(route, headers=headers)
        assert result.status_code == code
        if code == 200:
            assert result.json()["total_seats"] >= result.json()["enabled_seats"] >= 0
        else:
            assert result.json()["code"] == "forbidden"


async def test_deleted_owner_loses_session(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    headers = await sign_in(c)
    digest = sha256(headers["Authorization"].split()[1].encode()).digest()
    async with c.sessions.begin() as db:
        await db.execute(delete(User).where(User.email == c.email))
    async with c.sessions() as db:
        assert await db.get(AccessSession, digest) is None
    assert (await c.client.get("auth/me", headers=headers)).status_code == 401


async def test_cannot_issue_with_stale_credentials(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    async with c.sessions.begin() as db:
        user = await db.scalar(select(User).where(User.email == c.email))
        assert user
    async with c.sessions.begin() as db:
        await db.execute(
            update(User).where(User.id == user.id).values(password_hash="invalidated")
        )
    async with c.sessions.begin() as db:
        assert not await access.issue(db, user, secrets.token_bytes(32), 600)


@pytest.mark.concurrency
async def test_simultaneous_logout(auth_case: AuthCase) -> None:
    c = auth_case
    await register(c)
    headers = await sign_in(c)
    results = await asyncio.gather(
        *(c.client.post("auth/logout", headers=headers) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [204, 401]
    assert (await c.client.get("auth/me", headers=headers)).status_code == 401
