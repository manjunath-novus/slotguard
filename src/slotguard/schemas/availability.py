"""Public counts only. Never store reservations, users or tokens in this model."""

from typing import Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    NonNegativeInt,
    model_validator,
)


class Availability(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    as_of: AwareDatetime
    total: NonNegativeInt
    available: NonNegativeInt
    disabled: NonNegativeInt
    held: NonNegativeInt
    confirmed: NonNegativeInt

    @model_validator(mode="after")
    def counts_match(self) -> Self:
        if self.total != self.available + self.disabled + self.held + self.confirmed:
            raise ValueError("Seat counts must add up to total")
        return self
