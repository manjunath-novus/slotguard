"""Reusable request dependencies for authentication and authorization."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.cache.availability import AvailabilityCache
from slotguard.core.errors import AppError
from slotguard.db.session import get_session
from slotguard.schemas.accounts import Account
from slotguard.services import access

Database = Annotated[AsyncSession, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)


def availability_cache(request: Request) -> AvailabilityCache:
    cache: AvailabilityCache = request.app.state.availability
    return cache


SummaryCache = Annotated[AvailabilityCache, Depends(availability_cache)]


async def require_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None:
        raise access.unauthorized()
    return credentials.credentials


Token = Annotated[str, Depends(require_token)]


async def current_user(db: Database, token: Token) -> Account:
    return await access.authenticate(db, token)


CurrentUser = Annotated[Account, Depends(current_user)]


async def require_admin(user: CurrentUser) -> Account:
    if user.role != "ADMIN":
        raise AppError(403, "forbidden", "Administrator access required.")
    return user
