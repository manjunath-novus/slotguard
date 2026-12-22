"""Account endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from slotguard.api.dependencies import CurrentUser, Database, Token
from slotguard.core.errors import Problem
from slotguard.core.passwords import Passwords
from slotguard.schemas.accounts import AccessToken, Account, Credentials, Registration
from slotguard.services import access, accounts

router = APIRouter(prefix="/auth", tags=["Authentication"])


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


@router.post("/login", responses={401: {"model": Problem}, 422: {"model": Problem}})
async def login(
    data: Credentials,
    db: Database,
    passwords: PasswordService,
    request: Request,
    response: Response,
) -> AccessToken:
    response.headers["Cache-Control"] = "no-store"
    ttl: int = request.app.state.session_ttl_seconds
    return await access.login(db, passwords, data, ttl)


@router.get("/me", responses={401: {"model": Problem}})
async def me(user: CurrentUser, response: Response) -> Account:
    response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/logout", status_code=204, responses={401: {"model": Problem}})
async def logout(db: Database, token: Token) -> Response:
    await access.logout(db, token)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
