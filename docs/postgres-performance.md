# PostgreSQL performance investigation

The question is how much work each competing customer performs while the
seat is locked. Compare the database workload with the HTTP benchmark
before drawing conclusions about response time.

## Reproduce

Use the local development or testing stack with the default settings and
a migrated SlotGuard database. Keep other workloads off this database.
Run the same commands before and after changing the service.

```powershell
docker compose up -d --build --wait postgres redis api
uv run --locked alembic upgrade head
uv run --locked alembic check
uv run --locked python scripts/profile_postgres.py
uv run --locked --group benchmark python scripts/benchmark.py --profile standard --repeat 3
```

Reports go to the ignored `benchmarks/output/` directory. Save the commit,
machine, pool settings and each report name. Compare like-for-like runs.
Use this PowerShell snippet to read the latest plan tree.

```powershell
$file = Get-ChildItem benchmarks/output/postgres-*.json |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$report = Get-Content -Raw $file.FullName | ConvertFrom-Json
$report.plans.availability.Plan | ConvertTo-Json -Depth 25
$report.bursts | ConvertTo-Json -Depth 5
```

## Three measurements

1. **Execution plans.** A dedicated transaction copies the public events,
   seats and reservations table definitions and indexes to temporary tables.
   It loads 50 concerts, 10,000 seats, 40,000 expired rows and 1,000 live
   holds, then analyzes only the copies. The profiler runs the repository
   availability SQL and two representative point lookups with
   `EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON)`. Each temporary
   table disappears at commit. The run checks 180 available and 20 held
   seats for the chosen event.
2. **Service contention.** One warm-up and three measured bursts use real
   migrated tables and separate sessions. Each burst creates a fresh seat
   and an account per task. A barrier starts the calls to the actual hold
   service together. Only a single winning response and the expected
   seat_taken errors pass. A fresh session checks the persisted reservation,
   owner and deadline before fixture cleanup. HTTP, rate admission, optional
   idempotency keys and Redis invalidation are outside this measurement.
3. **Endpoint latency.** Run the existing [mixed Locust workload](load-testing.md)
   with `--repeat 3` or `--repeat 5`. Each run verifies its own database rows.
   The series report records the median of each per-run metric. A median of
   p95 values differs from the p95 of all requests combined. Keep the individual
   reports so the spread remains visible.

## How to interpret the numbers

- `acquisition_ms` spans service entry to the SQLAlchemy checkout event.
  It includes pool queueing, connection creation, pre-ping and scheduling.
- `seat_statement_ms` brackets the seat SELECT FOR UPDATE at the driver.
  It includes network, execution, lock waiting and task scheduling. It cannot
  isolate lock time. The hold contention integration tests separately observe
  PostgreSQL blocking with pg_blocking_pids.
- The profiler counts SQLAlchemy cursor executions, including SET LOCAL.
  It excludes connection setup, driver-level ping and transaction control.
  A counted UPDATE may change zero rows. Timings use nearest-rank p95.
- Inspect inner plan nodes, actual rows, loops, index names and local buffer
  hits. PostgreSQL can efficiently scan all 50 events and still use indexes
  for seat lookups. Temporary objects use local buffers and may have different
  index names. These plans omit application triggers, foreign keys and other
  sessions. They do not predict wall time under lock contention.
- CI runs the four-user probe. No plan shape or latency threshold is required.
  An unexpected status, missing observation or inconsistent winner fails the run.

## Baseline at 3c0f22d

On 29 December 2026 a native PostgreSQL 17.12 run with five pooled and five
overflow connections used the copied partial active-seat index for the
point lookup. The availability aggregate used a sequential scan of the small
events table and bitmap index scans for seats and active reservations.

Each 20-user burst observed 20 SET, 80 SELECT, 20 UPDATE and 20 INSERT
statements. One hold succeeded, 19 requests returned seat_taken and no
fixture remained. The repeated attempts to expire and insert on the losing
path are a candidate for reducing work while the seat is locked.

## Debugging and rollback

Use `--users 4` for a short diagnostic. A lock timeout or a 503 invalidates
the sample. Inspect database and API logs before retrying. Compare pool
configuration between runs and check local resource pressure. Never raise
timeouts to improve a benchmark score. The probe requires temporary table
privileges and creates no permanent schema objects. If interrupted, inspect
development fixtures before rerunning.

## Candidate change and measured limits

The transaction still locks the seat first. The next statement reads the active
claim and samples the database clock together. A LEFT JOIN against a one-row
target returns the time even when there is no claim. A second statement matters
because the snapshot for the locking statement can predate a wait at READ
COMMITTED. A waiting request can now see a hold committed during that wait.

A live hold or confirmation returns seat_taken after the usual eligibility
checks. Only an overdue hold needs the conditional expiry UPDATE. An empty
seat still needs the INSERT. The unique index and targeted ON CONFLICT
clause remain the final safeguard if the read misses a concurrent writer.
The transaction still rolls back the expiry if the replacement fails.

### Evidence from 29 December 2026

The [comparison data](../benchmarks/examples/hold-comparison.json) comes from
one shared Linux environment with Python 3.12.16, native PostgreSQL 17.12,
Redis 7.4.2 and one Uvicorn process. Both versions used the same pool limits.
The service probe and HTTP workload are separate experiments.

| Per fresh seat, 20 simultaneous service calls | Baseline | Candidate |
| --- | ---: | ---: |
| SET and SELECT | 100 | 100 |
| Expiry UPDATE attempts | 20 | 0 |
| INSERT attempts | 20 | 1 |
| Total cursor executions | 140 | 101 |
| Winners / conflicts | 1 / 19 | 1 / 19 |

Each completed three-burst series reproduced its counts. This is 39 fewer
statements per burst (27.9%). These counts measure attempts, not rows written.
Two earlier candidate probes aborted, one at pool checkout and one at the
PostgreSQL lock timeout. Both failed the correctness check. The same timeout
settings were kept for the completed series.

| Median of three standard Locust runs | Baseline | Candidate |
| --- | ---: | ---: |
| Overall requests/s | 45.84 | 35.52 |
| Hold p95 (ms) | 1907.681 | 1955.933 |
| Hold p99 (ms) | 2246.455 | 2118.075 |
| Availability p95 (ms) | 482.613 | 498.576 |

Each run served 600 reads and 200 hold attempts with 20 verified winners,
180 conflicts and zero unexpected HTTP outcomes. The baseline used three
separate invocations. The candidate used --repeat 3. These were sequential
measurements with variable host load and Redis bypass counts. One baseline
run overlapped other diagnostics. Candidate hold p95 ranged from 1825 to
5631 ms. The lower median throughput and higher median p95 motivated a separate
Windows comparison. The Linux measurements do not demonstrate an
end-to-end speedup in that environment. Alternate versions and retain failures in future trials.

## Windows local benchmark comparison

Measured on 29 December 2026 using the standard Locust
profile with three runs per implementation.

| Metric | Baseline | Optimized | Improvement |
|---|---:|---:|---:|
| Throughput (requests/s) | 120.72 | 130.51 | 8.11% |
| Hold P95 (ms) | 329.400 | 255.838 | 22.33% |
| Hold P99 (ms) | 379.177 | 273.503 | 27.87% |
| Read P95 (ms) | 87.783 | 65.500 | 25.38% |

The Windows measurements showed improved throughput
and latency following the reservation optimization.

These results represent local sequential benchmark runs.
Performance depends on hardware, concurrent workloads,
connection pooling and database conditions.
