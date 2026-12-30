"""Run bounded local acceptance checks and save their outcomes as JSON."""

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from prometheus_client.parser import text_string_to_metric_families

from slotguard.core.config import Settings

ROOT = Path(__file__).resolve().parents[1]
Step = tuple[str, Callable[[], None]]


class DemoError(RuntimeError):
    """A release check failed with a client-safe explanation."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise DemoError(reason)


def validate_settings(settings: Settings, port: int) -> None:
    require(
        settings.environment in {"development", "testing"}
        and settings.db_host == settings.redis_host == "127.0.0.1"
        and settings.db_name == settings.db_user == "slotguard"
        and settings.api_v1_prefix == "/api/v1"
        and 1 <= port <= 65535,
        "Use an isolated loopback development stack with the default API prefix.",
    )


def ready(client: httpx.Client, degraded: bool, package_version: str) -> None:
    response = client.get("/health/ready")
    expected = {
        "status": "degraded" if degraded else "ready",
        "database": "connected",
        "redis": "unavailable" if degraded else "connected",
    }
    require(
        response.status_code == 200 and response.json() == expected,
        "Unexpected readiness. Check PostgreSQL and Redis.",
    )
    schema = client.get("/openapi.json")
    require(
        schema.status_code == 200
        and schema.json().get("info", {}).get("version") == package_version,
        "API version mismatch. Rebuild the API from the current checkout.",
    )


def metrics(client: httpx.Client) -> None:
    response = client.get("/metrics")
    require(
        response.status_code == 200
        and response.headers.get("content-type", "").startswith("text/plain"),
        "Prometheus scrape failed.",
    )
    # Positive cumulative samples prove the route is instrumented. They do not
    # measure this run alone. The race scripts independently check exact outcomes.
    seen: set[tuple[str, str]] = set()
    names = {
        "slotguard_http_requests_total",
        "slotguard_http_request_duration_seconds_count",
    }
    for family in text_string_to_metric_families(response.text):
        for sample in family.samples:
            if (
                sample.name in names
                and sample.labels.get("method") == "POST"
                and sample.labels.get("route")
                in {"/reservations", "/api/v1/reservations"}
                and sample.value > 0
            ):
                seen.add((sample.name, sample.labels.get("status_code", "")))
    require(
        all((name, code) in seen for name in names for code in ("201", "409")),
        "Reservation success/conflict metrics missing.",
    )


def scenario_commands(degraded: bool) -> list[tuple[str, str, tuple[str, ...]]]:
    """Normal and degraded suites use the same strict reservation scripts."""
    mode = ("--expect-degraded",) if degraded else ()
    commands: list[tuple[str, str, tuple[str, ...]]] = []
    if not degraded:
        commands.extend(
            [
                ("authentication", "check_auth.py", ()),
                ("inventory", "check_inventory.py", ()),
            ]
        )
    commands.extend(
        [
            ("availability", "check_availability.py", mode),
            ("hold_budget_and_replay", "check_hold_limit.py", mode),
            ("one_seat", "race_holds.py", ("--seats", "1", *mode)),
        ]
    )
    if not degraded:
        commands.append(("ten_seats", "race_holds.py", ("--seats", "10")))
    commands.append(("resolution", "race_resolution.py", mode))
    return commands


def child(script: str, port: int, args: tuple[str, ...]) -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), "--port", str(port), *args],
        cwd=ROOT,
        check=False,
        timeout=120,
    )
    require(result.returncode == 0, f"{script} exited {result.returncode}.")


def run_steps(steps: Iterable[Step], report: dict[str, Any]) -> bool:
    """Stop at the first failed check, and never record unrun checks as passed."""
    for name, check in steps:
        print(f"\n--- {name} ---", flush=True)
        start = perf_counter()
        try:
            check()
        except Exception as exc:
            detail = str(exc) if isinstance(exc, DemoError) else type(exc).__name__
            report["steps"].append(
                {
                    "name": name,
                    "passed": False,
                    "seconds": round(perf_counter() - start, 3),
                    "error": detail,
                }
            )
            print(f"FAIL {name}: {detail}", flush=True)
            return False
        report["steps"].append(
            {"name": name, "passed": True, "seconds": round(perf_counter() - start, 3)}
        )
    return True


def main(port: int, degraded: bool) -> int:
    validate_settings(Settings(), port)
    require(Path.cwd() == ROOT, "Run from the SlotGuard repository root.")
    package_version = version("slotguard")
    destination = ROOT / "benchmarks" / "output" / f"demo-{uuid4()}.json"
    report: dict[str, Any] = {
        "package_version": package_version,
        "utc": datetime.now(UTC).isoformat(),
        "port": port,
        "mode": "degraded" if degraded else "normal",
        "steps": [],
        "passed": False,
    }
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15
    ) as client:
        steps: list[Step] = [
            ("readiness_and_version", lambda: ready(client, degraded, package_version))
        ]

        def command(script: str, args: tuple[str, ...]) -> Callable[[], None]:
            return lambda: child(script, port, args)

        steps.extend(
            (name, command(script, args))
            for name, script, args in scenario_commands(degraded)
        )
        steps.extend(
            [
                ("metrics", lambda: metrics(client)),
                ("final_readiness", lambda: ready(client, degraded, package_version)),
            ]
        )
        report["planned_steps"] = [name for name, _ in steps]
        try:
            report["passed"] = run_steps(steps, report)
        finally:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            print(f"Report: {destination.relative_to(ROOT)}")
    if report["passed"]:
        print(f"PASS {report['mode']} release demo")
        return 0
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--expect-degraded", action="store_true")
    args = parser.parse_args()
    try:
        sys.exit(main(args.port, args.expect_degraded))
    except DemoError as exc:
        sys.exit(str(exc))
