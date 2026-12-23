"""Public concert discovery and protected event creation."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from slotguard.api.dependencies import Database, Token
from slotguard.core.errors import Problem
from slotguard.schemas.events import EventPage, EventView, NewEvent
from slotguard.services import events

router = APIRouter(tags=["Events"], responses={422: {"model": Problem}})


@router.post(
    "/admin/events",
    status_code=201,
    responses={401: {"model": Problem}, 403: {"model": Problem}},
)
async def create_event(data: NewEvent, db: Database, token: Token) -> EventView:
    return await events.create(db, token, data)


@router.get("/events")
async def list_events(
    db: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=80)] = None,
) -> EventPage:
    return await events.upcoming(db, limit, cursor)


@router.get("/events/{event_id}", responses={404: {"model": Problem}})
async def get_event(event_id: UUID, db: Database) -> EventView:
    return await events.detail(db, event_id)
