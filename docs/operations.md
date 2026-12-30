# Local operations and troubleshooting

Use the dedicated loopback Compose stack described in the [README](../README.md).
Do not run destructive experiments against shared or deployed data.

## Before a demo

```powershell
docker compose ps
Invoke-RestMethod http://127.0.0.1:8010/health/ready
uv run --locked alembic current
uv run --locked alembic check
```

Expect API, PostgreSQL and Redis healthy, readiness ready, and migration
0005_idempotency_keys at head. Apply migrations explicitly if needed.
Keep the expiry poller idle while running tests or load fixtures.

## Failure matrix

| Observation | Meaning and action |
| --- | --- |
| /health/live returns 200 | API process can answer; this does not validate dependencies |
| /health/ready returns 200 ready | Database and Redis probes succeeded |
| /health/ready returns 200 degraded | PostgreSQL reachable, Redis unavailable; inspect cache and limiter warnings |
| /health/ready returns 503 unavailable | PostgreSQL probe failed; wait for recovery before allocating |
| 409 seat_taken | Contender lost a valid allocation race |
| 429 hold_rate_limited | Rate budget exhausted; observe Retry-After |
| 503 reservation_busy | Bounded connection or lock wait failed; retry with the same key and reconcile |
| 500 | Unexpected failure; record the run, inspect logs and do not count as a conflict |
| alembic check fails | Compare migration state and model definitions before changing a revision |

Read logs without printing environment secrets.

```powershell
docker compose logs --tail 100 api postgres redis
```

Checkout timeouts differ from lock timeouts and connection-establishment
timeouts. Inspect the specific logged cause. Raising a timeout can move
failures into tail latency; it does not remove contention. Do not increase
pool size without budgeting all API and worker processes.

## Deliberate Redis outage

Use an isolated stack which starts in ready state. The PostgreSQL service
must stay running. This test briefly interrupts Redis caches and budgets.
Always restore Redis even if a race fails.

```powershell
docker compose stop redis
if ($LASTEXITCODE -ne 0) { throw "Could not stop Redis" }
try {
    Invoke-RestMethod http://127.0.0.1:8010/health/ready
    uv run --locked python scripts/check_availability.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Cache fallback failed" }
    uv run --locked python scripts/check_hold_limit.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Admission fallback failed" }
    uv run --locked python scripts/race_holds.py --seats 1 --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Race failed" }
    uv run --locked python scripts/race_resolution.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Resolution failed" }
}
finally {
    docker compose up -d --wait redis
    if ($LASTEXITCODE -ne 0) { throw "Redis restoration failed" }
}
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

Expect BYPASS for summaries, a replay instead of rate-limit rejection, and
one active owner verified independently by PostgreSQL in the race.
The final readiness should be ready. For other port settings, add --port
to scripts and change the health URL.

## Worker operation

```powershell
docker compose --profile maintenance up -d --build expiry
docker compose --profile maintenance logs --tail 50 expiry
docker compose --profile maintenance stop expiry
```

This expiry worker changes due holds across the configured local database.
For a safe recovery demonstration on a disposable database, use
`uv run --locked pytest -vs tests/integration/test_expiration_worker.py::test_worker_process_restart_before_commit`.
For additional details see [expiry-worker.md](expiry-worker.md).

## Safe cleanup and diagnostics

The demos remove their own fixtures by UUID and retain history in regular
operation. An interrupted demo can leave synthetic rows behind. Inspect
its logged run ID before removing fixtures; do not truncate unrelated
reservations or flush Redis. `docker compose down` stops containers while
preserving the PostgreSQL volume. Do not use volume deletion as a routine
repair. A production deployment needs a verified backup/restore and
migration rollout strategy.

Review [operational metrics](observability.md) for bounded labels and local
scraping. Do not expose metrics publicly without an access policy.
