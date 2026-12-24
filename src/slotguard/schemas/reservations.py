"""Hold ownership and deadlines are assigned by the server."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class HoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    seat_id: UUID


class ReservationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    seat_id: UUID
    status: Literal["HELD", "CONFIRMED", "CANCELLED", "EXPIRED"]
    held_at: datetime
    expires_at: datetime
    resolved_at: datetime | None
