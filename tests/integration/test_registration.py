"""Verify public registration and committed data through separate sessions."""

import asyncio

import pytest
from argon2 import PasswordHasher
from sqlalchemy import select

from slotguard.db.inventory import User

from .auth_helpers import AuthCase

pytestmark = [pytest.mark.integration, pytest.mark.services]


async def test_register_persists_only_hash(auth_case: AuthCase) -> None:
    c = auth_case
    response = await c.client.post(
        "auth/register", json=c.credentials | {"email": f" {c.email.upper()} "}
    )
    assert response.status_code == 201
    async with c.sessions() as db:
        user = await db.scalar(select(User).where(User.email == c.email))
        assert user is not None
        assert response.json() == {"id": str(user.id), "role": "USER", "email": c.email}
        assert user.password_hash.startswith("$argon2id$")
        assert PasswordHasher().verify(user.password_hash, c.password)
        assert c.password not in user.password_hash


@pytest.mark.concurrency
async def test_concurrent_duplicate_registration(auth_case: AuthCase) -> None:
    c = auth_case
    results = await asyncio.gather(
        c.client.post("auth/register", json=c.credentials),
        c.client.post("auth/register", json=c.credentials | {"email": c.email.upper()}),
    )
    created, conflict = sorted(results, key=lambda r: r.status_code)
    assert (created.status_code, conflict.status_code) == (201, 409)
    assert conflict.json()["code"] == "email_unavailable"
    assert c.password not in conflict.text
    async with c.sessions() as db:
        rows = await db.scalars(select(User).where(User.email == c.email))
        assert str(rows.one().id) == created.json()["id"]
