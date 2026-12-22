"""Account endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from slotguard.core.errors import Problem
from slotguard.core.passwords import Passwords
from slotguard.db.session import get_session
from slotguard.schemas.accounts import Account, Registration
from slotguard.services import accounts

router = APIRouter(prefix="/auth", tags=["Authentication"])

Database = Annotated[AsyncSession, Depends(get_session)]


def get_passwords(request: Request) -> Passwords:
    passwords: Passwords = request.app.state.passwords
    return passwords


PasswordService = Annotated[Passwords, Depends(get_passwords)]


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": Problem}, 422: {"model": Problem}},
)
async def register(
    data: Registration, db: Database, passwords: PasswordService
) -> Account:
    return await accounts.register(db, passwords, data)
