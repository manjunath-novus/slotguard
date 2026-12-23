"""Bounded input and public inventory projections."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
)

Label = Annotated[
    str,
    StringConstraints(min_length=1, max_length=32, pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)*$"),
]


class SeatBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[Label] = Field(min_length=1, max_length=500)

    @field_validator("labels")
    @classmethod
    def distinct(cls, labels: list[str]) -> list[str]:
        if len(labels) != len(set(labels)):
            raise ValueError("Labels must be unique within the request")
        return labels


class SeatEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_enabled: StrictBool
    expected_version: int = Field(strict=True, ge=1, le=2147483647)


class SeatRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    label: str
    is_enabled: bool
    version: int


class CreatedSeats(BaseModel):
    items: list[SeatRecord]


class SeatView(SeatRecord):
    state: Literal["DISABLED", "AVAILABLE", "HELD", "CONFIRMED"]


class SeatPage(BaseModel):
    items: list[SeatView]
    next_after: str | None
