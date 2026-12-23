"""Concert inputs and stable pagination over start time and UUID."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class NewEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00]+$")
    venue: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00]+$")
    starts_at: AwareDatetime

    @field_validator("starts_at", mode="before")
    @classmethod
    def require_iso(cls, value: object) -> object:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Provide an ISO timestamp with an explicit offset")
        return value

    @field_validator("starts_at")
    @classmethod
    def to_utc(cls, value: datetime) -> datetime:
        try:
            return value.astimezone(UTC)
        except OverflowError as exc:
            raise ValueError("Timestamp outside UTC range") from exc


class EventView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    venue: str
    starts_at: datetime


class EventPage(BaseModel):
    items: list[EventView]
    next_cursor: str | None
