"""Validate requests without needing PostgreSQL or Redis."""

import secrets

import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from slotguard.core.passwords import Passwords
from slotguard.schemas.accounts import Registration


@pytest.mark.parametrize(
    "changes",
    [
        {"email": "missing-at-sign"},
        {"role": "ADMIN"},
        {"password": "short"},
        {"password": " " * 20},
        {"password": "x" * 129},
        {"password": 123456},
        {"password": "e\u0301" * 8},
    ],
)
async def test_registration_rejects_bad_input_without_echo(
    client: AsyncClient, changes: dict[str, object]
) -> None:
    data = {
        "email": "test@example.com",
        "password": secrets.token_urlsafe(20),
    } | changes
    response = await client.post("/api/v1/auth/register", json=data)
    assert response.status_code == 422
    assert response.json() == {
        "code": "invalid_request",
        "message": "Check the request fields and their lengths.",
    }
    assert response.headers["cache-control"] == "no-store"


async def test_password_hash_has_per_account_salt() -> None:
    secret = SecretStr(secrets.token_urlsafe(24))
    passwords = Passwords()
    assert await passwords.hash(secret) != await passwords.hash(secret)


def test_password_normalization_preserves_spaces() -> None:
    phrase = " e\u0301" * 16
    data = Registration(email="A@EXAMPLE.COM", password=SecretStr(phrase))
    assert data.password.get_secret_value() == " é" * 16
    assert data.email == "a@example.com"
    assert phrase not in repr(data)
