"""Integration tests for Prometheus HTTP metrics."""

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration


async def test_metrics_endpoint_exposes_request_count_and_duration(
    client: AsyncClient,
) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert metrics.headers["content-type"].startswith("text/plain")
    assert (
        'slotguard_http_requests_total{method="GET",route="/health/live",'
        'status_code="200"} 1.0'
    ) in metrics.text
    assert (
        'slotguard_http_request_duration_seconds_count{method="GET",'
        'route="/health/live",status_code="200"} 1.0'
    ) in metrics.text


async def test_unmatched_paths_do_not_create_high_cardinality_labels(
    client: AsyncClient,
) -> None:
    private_path = "/private-resource-unique-77391"
    response = await client.get(private_path)
    assert response.status_code == 404

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert private_path not in metrics.text
    assert 'route="unmatched",status_code="404"' in metrics.text
    assert 'route="/metrics"' not in metrics.text


async def test_metrics_scrapes_are_not_counted(client: AsyncClient) -> None:
    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert 'route="/metrics"' not in metrics.text
