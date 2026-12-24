# Can 100 customers hold the same seat?

This bounded local check releases 100 authenticated HTTP requests from a
shared asyncio barrier. Database work queues through the real connection
pool. Simultaneous client release does not imply 100 simultaneous SQL
statements. A hold is temporary. A successful response is not a sale.

## Run in PowerShell

Use only the local development stack. The default API port is 8010.
Use --port to override it. Keep the default 300-second hold duration
for this exercise so the first winner remains active during verification.

```powershell
docker compose up -d --build --wait
uv run --locked alembic upgrade head
uv run --locked pytest -m concurrency -v
uv run --locked python scripts/race_holds.py
uv run --locked python scripts/race_holds.py --seats 10
```

For the optional Redis outage exercise, start with all three services healthy.
This temporarily stops only the project's local Redis service. Its data is
ephemeral. The API stays running and readiness must report degraded.

```powershell
docker compose stop redis
if ($LASTEXITCODE -ne 0) { throw "Could not stop local Redis" }
try {
    uv run --locked python scripts/race_holds.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Degraded run failed" }
} finally {
    docker compose up -d --wait redis
}
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

To exercise two processes, leave the database and Redis running. Use a
separate API port and the same local environment. Stop it with Ctrl+C.

```powershell
# Terminal 1
uv run --locked uvicorn slotguard.main:create_app --factory --workers 2 --host 127.0.0.1 --port 8011
# Terminal 2
uv run --locked python scripts/race_holds.py --port 8011
```

## Pass criteria

| Seats | Users per seat | HTTP 201 | HTTP 409 seat_taken | Live HELD rows |
|---:|---:|---:|---:|---:|
| 1 | 100 | 1 | 99 | 1 |
| 10 | 10 | 10 | 90 | 10 |

- Each run seeds a unique concert, seats and 100 synthetic user sessions
  in PostgreSQL. Registration and password verification are outside the
  measured window. Every POST goes through the server's bearer-token check.
- The script rejects any timeout, unexpected status, wrong conflict code,
  repeated winning seat, mismatch in reservation ID or owner, expired claim,
  missing seat, extra history or incorrect public state.
- The observer reads the committed rows through a separate SQLAlchemy
  session. No Redis data is consulted. The script removes its fixtures in a
  finally block. A forced process kill can interrupt cleanup. Inspect only
  the printed event UUID if diagnosing leftover data.
- A separate integration test observes a blocked writer with pg_blocking_pids
  and verifies another seat in the same event remains writable. A second
  test races 12 requests to reclaim one overdue hold and checks both rows.
- The normal CI workflow runs both healthy scenarios. The outage exercise
  is manual so it cannot interfere with other checks.

## Observed local results, 24 December 2026

Linux, Python 3.12.16, native PostgreSQL 17, Redis 7.4, Uvicorn on loopback,
up to ten pooled database connections per worker. Each row is a single
100-request burst with fresh fixtures. Responses per second includes
conflicts. Mean, nearest-rank p95 and p99 include client connection time.
This is a correctness exercise. The samples do not establish sustained
throughput, a scaling factor or a production service level.

| Workers | Redis | Seats | 201 / 409 | Held | Responses/s | Mean ms | p95 ms | p99 ms |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | Up | 1 | 1 / 99 | 1 | 102.4 | 633.2 | 904.6 | 919.2 |
| 1 | Up | 10 | 10 / 90 | 10 | 69.1 | 918.5 | 1374.7 | 1433.8 |
| 1 | Down | 1 | 1 / 99 | 1 | 113.5 | 513.2 | 811.2 | 833.1 |
| 2 | Up | 1 | 1 / 99 | 1 | 97.7 | 695.0 | 968.1 | 977.3 |
| 2 | Up | 10 | 10 / 90 | 10 | 219.6 | 296.7 | 409.9 | 425.5 |
| 2 | Down | 1 | 1 / 99 | 1 | 95.2 | 586.3 | 979.1 | 1007.5 |

If a run reports 503, check for unrelated long transactions, pool pressure
or a slow local stack. The check must fail on a 503. Never count it as a
seat conflict. Investigate 401 by checking that the API and the CLI use
the same database and that the API image is current.


## Windows Docker Desktop verification

Measured on 24 December 2026 using the local Docker Compose stack,
PostgreSQL 17, Redis 7 and the FastAPI application.

Each experiment released 100 authenticated HTTP requests concurrently.
A separate PostgreSQL query verified reservation ownership, active hold
counts and inventory consistency after every run.

| Scenario | Requests | Created | Conflicts | Responses/s | Mean ms | P95 ms | P99 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| Single seat, run 1 | 100 | 1 | 99 | 39.8 | 1586.7 | 2250.3 | 2339.9 |
| Ten seats, run 1 | 100 | 10 | 90 | 41.2 | 1317.9 | 2245.6 | 2303.3 |
| Single seat, run 2 | 100 | 1 | 99 | 38.4 | 1557.9 | 2195.6 | 2408.9 |
| Ten seats, run 2 | 100 | 10 | 90 | 44.1 | 1330.9 | 2093.6 | 2136.1 |
| Redis unavailable | 100 | 1 | 99 | 41.1 | 1593.9 | 2156.0 | 2294.0 |

### Correctness observations

- 500 reservation requests across five independent experiments.
- 23 successful temporary holds and 477 expected conflicts.
- Zero duplicate active holds across the observed experiments.
- Every successful response matched the persisted reservation owner.
- Reservation correctness was preserved during Redis unavailability.
- Readiness recovered after Redis restarted.
- Synthetic test data was removed after each successful experiment.

### Measurement limitations

These results describe short local concurrency bursts.
Throughput includes successful responses and expected conflicts.
Sustained throughput, production capacity and performance under
continuous demand require separate load testing.
