"""Test release check orchestration without starting services."""

import importlib
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from slotguard.core.config import Settings


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("release_demo")


def test_suite_modes(demo: ModuleType) -> None:
    normal = demo.scenario_commands(False)
    fallback = demo.scenario_commands(True)
    assert [item[0] for item in normal] == [
        "authentication",
        "inventory",
        "availability",
        "hold_budget_and_replay",
        "one_seat",
        "ten_seats",
        "resolution",
    ]
    assert [item[0] for item in fallback] == [
        "availability",
        "hold_budget_and_replay",
        "one_seat",
        "resolution",
    ]
    assert all("--expect-degraded" in item[2] for item in fallback)
    assert all("--expect-degraded" not in item[2] for item in normal)


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment": "production"},
        {"db_host": "database.example"},
        {"redis_host": "cache.example"},
        {"db_name": "other"},
        {"api_v1_prefix": "/custom"},
    ],
)
def test_reject_nonlocal_settings(demo: ModuleType, overrides: dict[str, str]) -> None:
    settings = Settings(_env_file=None, environment="testing").model_copy(
        update=overrides
    )
    with pytest.raises(demo.DemoError, match="isolated loopback"):
        demo.validate_settings(settings, 8010)


def test_step_failure_stops_later_checks(demo: ModuleType) -> None:
    calls = []

    def fail() -> None:
        raise demo.DemoError("check failed")

    report = {"steps": []}
    assert not demo.run_steps(
        [
            ("first", lambda: calls.append("first")),
            ("failed", fail),
            ("unrun", lambda: calls.append("unrun")),
        ],
        report,
    )
    assert calls == ["first"]
    assert [step["passed"] for step in report["steps"]] == [True, False]
    assert report["steps"][1]["error"] == "check failed"


@pytest.mark.parametrize("degraded", [False, True])
def test_readiness_and_version(demo: ModuleType, degraded: bool) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/ready":
            return httpx.Response(
                200,
                json={
                    "status": "degraded" if degraded else "ready",
                    "database": "connected",
                    "redis": "unavailable" if degraded else "connected",
                },
            )
        return httpx.Response(200, json={"info": {"version": "1.0.0"}})

    with httpx.Client(
        transport=httpx.MockTransport(handle), base_url="http://127.0.0.1"
    ) as client:
        demo.ready(client, degraded, "1.0.0")
        with pytest.raises(demo.DemoError, match="Unexpected readiness"):
            demo.ready(client, not degraded, "1.0.0")
        with pytest.raises(demo.DemoError, match="API version mismatch"):
            demo.ready(client, degraded, "0.1.0")


@pytest.mark.parametrize("route", ["/reservations", "/api/v1/reservations"])
@pytest.mark.parametrize("include_conflict", [True, False])
def test_metrics_require_success_and_conflict(
    demo: ModuleType, include_conflict: bool, route: str
) -> None:
    samples = [
        f'{name}{{method="POST",route="{route}",status_code="{code}"}} 1.0'
        for code in (("201", "409") if include_conflict else ("201",))
        for name in (
            "slotguard_http_requests_total",
            "slotguard_http_request_duration_seconds_count",
        )
    ]

    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="\n".join(samples) + "\n", headers={"content-type": "text/plain"}
        )

    with httpx.Client(
        transport=httpx.MockTransport(handle), base_url="http://127.0.0.1"
    ) as client:
        if include_conflict:
            demo.metrics(client)
        else:
            with pytest.raises(demo.DemoError, match="metrics missing"):
                demo.metrics(client)
