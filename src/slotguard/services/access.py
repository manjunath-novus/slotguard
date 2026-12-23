"""Manage opaque access tokens without putting credentials or role claims in them."""

import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256

from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.errors import AppError
from slotguard.core.passwords import Passwords
from slotguard.repositories import access, accounts
from slotguard.schemas.accounts import AccessToken, Account, Credentials


def unauthorized() -> AppError:
    return AppError(401, "unauthorized", "Valid credentials are required.")


def token_digest(token: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise unauthorized()
    return sha256(token.encode("ascii")).digest()


async def login(
    db: AsyncSession, passwords: Passwords, data: Credentials, ttl: int
) -> AccessToken:
    async with db.begin():
        user = await accounts.by_email(db, data.email)

    # Complete one expensive password operation even for an unknown address.
    # The read transaction has ended before the worker starts.
    if user is None:
        await passwords.hash(data.password)
        raise unauthorized()
    if not await passwords.verify(user.password_hash, data.password):
        raise unauthorized()

    token = secrets.token_urlsafe(32)
    async with db.begin():
        if not await access.issue(db, user, token_digest(token), ttl):
            raise unauthorized()
    return AccessToken(access_token=token, expires_in=ttl)


async def authenticate(db: AsyncSession, token: str) -> Account:
    digest = token_digest(token)
    async with db.begin():
        user = await access.owner(db, digest)
        if user is None:
            raise unauthorized()
        return Account.model_validate(user)


async def logout(db: AsyncSession, token: str) -> None:
    digest = token_digest(token)
    async with db.begin():
        if not await access.revoke(db, digest):
            raise unauthorized()


@asynccontextmanager
async def admin_write(db: AsyncSession, token: str) -> AsyncIterator[None]:
    """Recheck authorization in the same transaction that commits the change."""
    async with db.begin():
        role = await access.lock_role(db, token_digest(token))
        if role is None:
            raise unauthorized()
        if role != "ADMIN":
            raise AppError(403, "forbidden", "Administrator access required.")
        yield
