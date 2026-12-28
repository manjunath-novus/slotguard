# Local reservation load test

Can SlotGuard keep serving availability reads while customers race for the
same two seats? This benchmark checks the winning reservations against
PostgreSQL before it saves a measurement. For the separate single-seat burst
with 100 customers, use [the hold race](hold-race.md).

## Reproduce in PowerShell

From the repository root with Docker Desktop and Python 3.12, use the
standard development configuration. Keep the API, database and Redis on
loopback. Use an isolated development database without other traffic.

```powershell
uv run --locked python scripts/init_env.py
docker compose up -d --build --wait postgres redis api
uv run --locked alembic upgrade head
Invoke-RestMethod http://127.0.0.1:8010/health/ready

uv run --locked --group benchmark python scripts/benchmark.py --profile smoke
uv run --locked --group benchmark python scripts/benchmark.py --profile standard
uv run --locked --group benchmark python scripts/benchmark.py --profile contention
```

The optional `benchmark` group installs Locust in the local environment.
For a custom loopback API port add `--port 8011` or the port you configured.
The default is 8010. The runner expects the default API prefix, a ready API,
the local slotguard database and matching local service ports in .env.
Keep the default 300-second hold TTL and 30-attempt account limit.
No benchmark-specific database migration is needed.

## Workload and expected results

| Profile | Users | Rounds | GET 200 | POST 201 | POST 409 | Requests |
|---|---:|---:|---:|---:|---:|---:|
| smoke | 4 | 2 | 24 | 4 | 4 | 32 |
| standard | 20 | 10 | 600 | 20 | 180 | 800 |
| contention | 40 | 10 | 1,200 | 20 | 380 | 1,600 |

1. A parent process creates one concert, two new seats per round, and
   short-lived sessions for separate synthetic customers. Three availability
   requests verify connectivity before spawning. The cache can expire during
   ramp-up. No specific hit rate is assumed.
2. A separate Locust process receives credentials through stdin. This keeps
   gevent out of the asyncio database process. Locust ramps at five users per
   second. A start gate excludes process startup and ramp-up from the timer.
3. In each round every customer reads availability three times, pausing
   100 ms after each read. All users meet at a barrier and then race for two
   fresh seats, with half the users assigned to each. A barrier releases
   clients together but cannot ensure simultaneous SQL execution.
4. Only a 409 carrying `seat_taken` counts as an expected conflict. Unexpected
   status codes (including 429 and 503), malformed responses, missing
   requests and transport errors fail the run. Reads check the event and
   consistent totals. They can observe different valid snapshots.
5. The parent compares the exact set of (seat, reservation, account) triples
   from HTTP with the database. It checks one unexpired HELD row per seat,
   unchanged inventory and the final public summary. The fixture context
   removes the synthetic rows on normal completion or a handled failure.
   Redis keys expire by TTL. A hard kill can interrupt cleanup, so keep
   the printed event ID for inspection.

## Interpret a report

A successful run writes `benchmarks/output/<profile>-<run-id>.json`, ignored
by Git. It includes the overall, read and hold distributions, cache outcomes,
status counts and verification result. CI runs the smoke profile and checks
correctness without imposing a machine-dependent latency threshold.

- Throughput divides completed requests by the measured wall time, including
  think time and barriers. Each endpoint uses the same wall-time denominator.
- Mean, p95 and p99 use Locust client timings in milliseconds. Percentiles
  select sorted sample number `ceil(p * n)`, starting at 1. The hold
  distribution includes both created holds and expected conflicts.
- This is a closed workload. Slower responses reduce how fast users send their
  next requests. Three reads for each hold can hide slow writes in the
  aggregate. Compare endpoints separately. The smoke sample is too small
  for reliable tail estimates.
- For comparisons keep machine, API workers, pool settings, cache, dataset
  and pacing constant. Record commit, hardware, software versions and logs.
  Repeat each profile at least three times and retain all runs.

## Observed local example

One sequential pass per profile on 2026-12-28, using the application from
`3fbe323` and this benchmark. The Linux sandbox ran Debian 13 x86-64
(AMD EPYC 7763, 9 logical processors visible), Python 3.12.16, Locust 2.48.0,
one Uvicorn 0.58.0 process on port 58010, PostgreSQL 17.12 and Redis 7.4.2.
All ran natively on the same host with default application pool settings
(5 pooled plus 5 overflow) and a 150 ms Redis operation timeout. Resource
sharing and scheduling can change the timings considerably.

| Profile | Seconds | Requests/s | Mean ms | p95 ms | p99 ms | Unexpected failures |
|---|---:|---:|---:|---:|---:|---:|
| smoke | 1.269 | 25.21 | 70.1 | 279.3 | 325.0 | 0 |
| standard | 19.869 | 40.26 | 350.3 | 1,335.4 | 1,720.9 | 0 |
| contention | 29.056 | 55.07 | 499.4 | 2,021.9 | 2,919.9 | 0 |

All three runs produced the expected response totals above. PostgreSQL
matched every winner. The isolated database had zero users, sessions,
events, seats and reservations after the runs. See the [recorded reports](../benchmarks/examples/local.json).

The 40-user run handled more requests per second, while hold p95 rose
from 1,715.8 ms to 2,692.7 ms. Read p95 rose from 431.3 ms to 704.0 ms.
API logs showed Redis timeouts during the 40-user run, including a rate
limiter bypass. Of 1,200 reads, 176 bypassed the cache. A bypass can also
occur when another reader is filling it. The count alone cannot identify
the cause. These samples describe this workload only. They do not establish
sustained capacity or prove where the bottleneck lies.

## Troubleshooting

- For readiness or warm-up failures check `docker compose ps`, the API port
  and whether Alembic points at the same database as the API.
- For unexpected statuses inspect `docker compose logs --tail 150 api`.
  Check the account budget on 429 and database timeouts on 503.
- Locust allows 10 seconds per request and 105 seconds for the workload.
  The parent caps the subprocess at 120 seconds. A timeout invalidates the run.
- The optional benchmark group is required each time you run the script.
  Keep the raw JSON local. Publish only measurements with their run context.
