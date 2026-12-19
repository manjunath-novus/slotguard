"""Integration tests for application health and API metadata."""

from importlib.metadata import version

import pytest
from httpx import AsyncClient


pytestmark = pytest.mark.integration


async def test_liveness_endpoint(
    client: AsyncClient,
) -> None:
    """Verify the application responds to liveness checks."""

    response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_liveness_content_type(
    client: AsyncClient,
) -> None:
    """Verify the liveness endpoint returns JSON."""

    response = await client.get("/health/live")

    assert response.headers["content-type"].startswith(
        "application/json"
    )


async def test_openapi_metadata(
    client: AsyncClient,
) -> None:
    """Verify API metadata matches project metadata."""

    response = await client.get("/openapi.json")

    assert response.status_code == 200

    schema = response.json()

    assert schema["info"]["title"] == "SlotGuard"
    assert schema["info"]["version"] == version("slotguard")
    assert "/health/live" in schema["paths"]


async def test_unsupported_health_method(
    client: AsyncClient,
) -> None:
    """Reject unsupported HTTP methods."""

    response = await client.post("/health/live")

    assert response.status_code == 405