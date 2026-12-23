"""Reject malformed input before any SQL executes."""

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from slotguard.schemas.events import NewEvent

VALID = {"title": "Concert", "venue": "Hall", "starts_at": "2099-04-10T19:00:00+05:30"}


@pytest.mark.parametrize(
    "invalid",
    [
        {"title": "   "},
        {"venue": "bad\x00text"},
        {"title": "a" * 161},
        {"venue": "\n"},
        {"starts_at": "2099-04-10T19:00:00"},
        {"starts_at": 9999999999},
        {"id": "custom"},
        {"starts_at": "0001-01-01T00:00:00+01:00"},
    ],
)
def test_event_input(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        NewEvent.model_validate(VALID | invalid)


@pytest.mark.parametrize(
    "params",
    [{"limit": "0"}, {"limit": "101"}, {"cursor": "bad"}, {"cursor": "no-time~no-id"}],
)
async def test_invalid_pagination(client: AsyncClient, params: dict[str, str]) -> None:
    response = await client.get("/api/v1/events", params=params)
    assert response.status_code == 422
    assert "code" in response.json()
