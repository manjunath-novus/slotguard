# Operational metrics

SlotGuard exposes an unauthenticated Prometheus scrape endpoint at
`GET /metrics`. The local Compose API port is bound to loopback. Do not expose
this endpoint on a public interface without adding an explicit access policy.

## HTTP metrics

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `slotguard_http_requests_total` | Counter | `method`, `route`, `status_code` | Completed requests by bounded route template and outcome |
| `slotguard_http_request_duration_seconds` | Histogram | `method`, `route`, `status_code` | Request duration distribution for latency percentiles |
| `slotguard_http_requests_in_progress` | Gauge | `method` | Requests currently handled by this process |

Unknown paths are grouped under `route="unmatched"`. Raw paths, user IDs,
seat IDs, event IDs, tokens and idempotency keys are never metric labels.
Scrapes of `/metrics` do not instrument themselves.

## Local check

With the API running, request the endpoint from PowerShell:

```powershell
Invoke-WebRequest http://127.0.0.1:8010/metrics |
    Select-Object -ExpandProperty Content
```

After a health request, the output should include a counter sample similar to:

```text
slotguard_http_requests_total{method="GET",route="/health/live",status_code="200"} 1.0
```

Prometheus histogram buckets can be queried with `histogram_quantile` to
estimate p95 or p99 over a chosen scrape interval. A single process-local
histogram is not a benchmark; run controlled load tests and report the exact
environment and duration with any result.

## Process model

This registry is isolated per FastAPI application instance. The current
Compose service runs one Uvicorn worker. Multi-worker deployments need a
Prometheus Python client multiprocess registry strategy before these metrics
can represent the whole service accurately.
