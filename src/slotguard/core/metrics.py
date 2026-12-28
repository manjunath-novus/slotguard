"""Low-cardinality HTTP metrics for one SlotGuard application process."""

from time import perf_counter
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


class HttpMetrics:
    """Keep application metrics isolated from other app instances and tests."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "slotguard_http_requests",
            "Completed HTTP requests handled by SlotGuard.",
            ("method", "route", "status_code"),
            registry=self.registry,
        )
        self.request_duration = Histogram(
            "slotguard_http_request_duration_seconds",
            "Time spent handling HTTP requests.",
            ("method", "route", "status_code"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
            registry=self.registry,
        )
        self.requests_in_progress = Gauge(
            "slotguard_http_requests_in_progress",
            "HTTP requests currently handled by SlotGuard.",
            ("method",),
            registry=self.registry,
        )


class HttpMetricsMiddleware:
    """Instrument HTTP requests with route templates instead of raw paths."""

    def __init__(self, app: Any, metrics: HttpMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("path") in {"/metrics", "/metrics/"}:
            await self.app(scope, receive, send)
            return

        raw_method = str(scope.get("method", "OTHER")).upper()
        method = raw_method if raw_method in _METHODS else "OTHER"
        status_code = 500
        started = perf_counter()
        self.metrics.requests_in_progress.labels(method=method).inc()

        async def capture_status(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            route = scope.get("route")
            route_name = getattr(route, "path", "unmatched")
            if not isinstance(route_name, str) or not route_name.startswith("/"):
                route_name = "unmatched"
            labels = {
                "method": method,
                "route": route_name,
                "status_code": str(status_code),
            }
            self.metrics.requests.labels(**labels).inc()
            self.metrics.request_duration.labels(**labels).observe(
                perf_counter() - started
            )
            self.metrics.requests_in_progress.labels(method=method).dec()
