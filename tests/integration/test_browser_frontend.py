"""Verify the bundled browser entry point and the configured API prefix."""

from httpx import AsyncClient


async def test_browser_assets(client: AsyncClient) -> None:
    response = await client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/app/"
    page = await client.get("/app/")
    assert page.status_code == 200
    assert "SlotGuard" in page.text
    assert "text/html" in page.headers["content-type"]
    for asset in (
        "style.css",
        "app.mjs",
        "api.mjs",
        "ui.mjs",
        "booking.mjs",
        "arena.webp",
    ):
        assert (await client.get(f"/app/{asset}")).status_code == 200
    assert (await client.get("/app/config.json")).json() == {"apiPrefix": "/api/v1"}
    assert (await client.get("/app/nonexistent")).status_code == 404
    assert (await client.get("/health/live")).status_code == 200
    schema = (await client.get("/openapi.json")).json()
    assert "/" not in schema["paths"]
    assert "/app/config.json" not in schema["paths"]
