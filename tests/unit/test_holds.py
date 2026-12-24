"""Verify hold boundaries independently of PostgreSQL."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from slotguard.core.config import Settings
from slotguard.schemas.reservations import HoldRequest


@pytest.mark.parametrize("ttl", [0, -1, 3601])
def test_invalid_duration(ttl: int) -> None:
    with pytest.raises(ValidationError):
        Settings(hold_ttl_seconds=ttl)


@pytest.mark.parametrize("field", ["user_id", "status", "expires_at", "held_at", "ttl"])
def test_server_controls_hold_fields(field: str) -> None:
    with pytest.raises(ValidationError):
        HoldRequest.model_validate(
            {"event_id": uuid4(), "seat_id": uuid4(), field: "override"}
        )
