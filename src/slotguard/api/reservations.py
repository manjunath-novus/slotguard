"""Create a hold and inspect its persisted state as its owner."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from slotguard.api.dependencies import Database, Token
from slotguard.core.errors import Problem
from slotguard.schemas.reservations import HoldRequest, ReservationView
from slotguard.services import reservations

router = APIRouter(
    prefix="/reservations",
    tags=["Reservations"],
    responses={
        401: {"model": Problem},
        404: {"model": Problem},
        422: {"model": Problem},
    },
)


@router.post(
    "", status_code=201, responses={409: {"model": Problem}, 503: {"model": Problem}}
)
async def hold(
    data: HoldRequest, db: Database, token: Token, request: Request, response: Response
) -> ReservationView:
    response.headers["Cache-Control"] = "no-store"
    return await reservations.hold(db, token, data, request.app.state.hold_ttl_seconds)


@router.get("/{reservation_id}")
async def detail(
    reservation_id: UUID, db: Database, token: Token, response: Response
) -> ReservationView:
    response.headers["Cache-Control"] = "no-store"
    return await reservations.detail(db, token, reservation_id)
