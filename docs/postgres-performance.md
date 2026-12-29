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
