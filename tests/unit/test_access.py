"""Offline tests for authentication boundaries."""

import secrets

import pytest
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError

from slotguard.core.config import Settings
from slotguard.core.passwords import Passwords


@pytest.mark.parametrize(
    "header", ["", "Basic example", "Bearer short", "Bearer " + "x" * 42 + "!"]
)
async def test_bad_token(client: AsyncClient, header: str) -> None:
    headers = {"Authorization": header} if header else {}
    for path in ("auth/me", "admin/inventory/summary"):
        result = await client.get("/api/v1/" + path, headers=headers)
        assert result.status_code == 401
        assert result.headers["www-authenticate"] == "Bearer"
        assert result.json()["code"] == "unauthorized"


@pytest.mark.parametrize("ttl", [0, 59, 86401])
def test_session_ttl_limits(ttl: int) -> None:
    with pytest.raises(ValidationError):
        Settings(session_ttl_seconds=ttl)


async def test_malformed_password_hash_rejected() -> None:
    assert not await Passwords().verify("invalid", SecretStr(secrets.token_urlsafe(32)))
