"""Seat management and a public, paginated availability snapshot."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from slotguard.api.dependencies import Database, SummaryCache, Token
from slotguard.core.errors import Problem
from slotguard.schemas.availability import Availability
from slotguard.schemas.seats import (
    CreatedSeats,
    Label,
    SeatBatch,
    SeatEdit,
    SeatPage,
    SeatRecord,
)
from slotguard.services import availability, seats

router = APIRouter(
    tags=["Seats"],
    responses={
        404: {"model": Problem},
        409: {"model": Problem},
        422: {"model": Problem},
    },
)
admin_errors: dict[int | str, dict[str, object]] = {
    401: {"model": Problem},
    403: {"model": Problem},
}


@router.post("/admin/events/{event_id}/seats", status_code=201, responses=admin_errors)
async def add_seats(
    event_id: UUID, data: SeatBatch, db: Database, token: Token, cache: SummaryCache
) -> CreatedSeats:
    return await seats.add(db, token, event_id, data, cache)


@router.patch("/admin/events/{event_id}/seats/{seat_id}", responses=admin_errors)
async def edit_seat(
    event_id: UUID,
    seat_id: UUID,
    data: SeatEdit,
    db: Database,
    token: Token,
    cache: SummaryCache,
) -> SeatRecord:
    return await seats.edit(db, token, event_id, seat_id, data, cache)


@router.get("/events/{event_id}/availability")
async def seat_counts(
    event_id: UUID, db: Database, cache: SummaryCache, response: Response
) -> Availability:
    """Read a short-lived, public inventory snapshot. A hold still requires PostgreSQL."""
    data, source = await availability.summary(db, cache, event_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Availability-Cache"] = source
    return data


@router.get("/events/{event_id}/seats")
async def list_seats(
    event_id: UUID,
    db: Database,
    response: Response,
    after: Label | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SeatPage:
    response.headers["Cache-Control"] = "no-store"
    return await seats.availability(db, event_id, after, limit)
