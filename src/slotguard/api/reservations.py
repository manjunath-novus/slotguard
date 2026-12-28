"""Owner-scoped commands and reads for concert reservations."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from slotguard.api.dependencies import Database, SummaryCache, Token
from slotguard.core.errors import Problem
from slotguard.schemas.reservations import HoldRequest, ReservationView
from slotguard.services import reservations
from slotguard.services.rate_limit import HoldLimiter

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
    "",
    status_code=201,
    responses={
        409: {"model": Problem},
        429: {
            "model": Problem,
            "description": "Per-account hold budget exhausted",
            "headers": {
                "Retry-After": {
                    "schema": {"type": "integer", "minimum": 1},
                    "description": "Seconds to wait before retrying",
                }
            },
        },
        503: {"model": Problem},
    },
)
async def hold(
    data: HoldRequest,
    db: Database,
    token: Token,
    cache: SummaryCache,
    request: Request,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)
    ] = None,
) -> ReservationView:
    response.headers["Cache-Control"] = "no-store"
    limiter: HoldLimiter = request.app.state.hold_limiter
    await limiter.check(db, token)
    result, replayed = await reservations.hold(
        db,
        token,
        data,
        request.app.state.hold_ttl_seconds,
        cache,
        idempotency_key,
        request.app.state.idempotency_ttl_seconds,
    )
    if replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return result


@router.get("/{reservation_id}")
async def detail(
    reservation_id: UUID, db: Database, token: Token, response: Response
) -> ReservationView:
    response.headers["Cache-Control"] = "no-store"
    return await reservations.detail(db, token, reservation_id)


@router.post(
    "/{reservation_id}/confirm",
    responses={409: {"model": Problem}, 503: {"model": Problem}},
)
async def confirm(
    reservation_id: UUID,
    db: Database,
    token: Token,
    response: Response,
    cache: SummaryCache,
) -> ReservationView:
    """Confirm an unexpired hold or return its existing confirmation."""
    response.headers["Cache-Control"] = "no-store"
    return await reservations.resolve(db, token, reservation_id, "CONFIRMED", cache)


@router.post(
    "/{reservation_id}/cancel",
    responses={409: {"model": Problem}, 503: {"model": Problem}},
)
async def cancel(
    reservation_id: UUID,
    db: Database,
    token: Token,
    response: Response,
    cache: SummaryCache,
) -> ReservationView:
    """Release an unconfirmed hold or return its existing cancellation."""
    response.headers["Cache-Control"] = "no-store"
    return await reservations.resolve(db, token, reservation_id, "CANCELLED", cache)
