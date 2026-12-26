# Expiring abandoned holds

A deadline can pass without another request for that seat. Until the row
leaves `HELD`, it occupies the partial unique index. The worker changes due
holds to `EXPIRED` so a quiet seat becomes available and its reservation
history stays intact. The API also checks deadlines inside its transactions.
A delayed worker cannot extend a customer's right to confirm.

## Verify recovery without touching existing holds

Start the project's local PostgreSQL server. The default Compose role can
create databases. The worker tests migrate a temporary `sg_expiry_<uuid>`
database, run the real SQL and remove that database during teardown. They
refuse a production configuration or a host outside the loopback allowlist.
If your role lacks `CREATEDB`, use the local Compose instance for this test.
The running worker itself only needs access to the migrated tables.

```powershell
docker compose up -d --wait postgres
uv run --locked pytest -v tests/integration/test_expiration_worker.py
```

To show the crash scenario on its own, run this from the repository root.

```powershell
uv run --locked pytest -vs tests/integration/test_expiration_worker.py::test_worker_process_restart_before_commit
```

1. A test transaction locks the retry table in the disposable database.
2. A worker process updates a due hold and blocks on its second statement.
   The test checks the blocking transaction and verifies that the worker
   owns the reservation lock.
3. The test terminates that worker before commit. A new transaction locks
   the same row and verifies `HELD` with no resolution timestamp.
4. A new process finds the same row, commits `EXPIRED` and exits.
   A final pass reports zero changes.

The other tests exercise rebooking with history, untouched future holds,
two overlapping transactions, a skipped lock and retry record retention.

## Run cleanup on the configured database

**Both modes change data across all accounts.** They expire due holds and
delete expired idempotency records. Use the isolated tests above for demos.
Stop any polling worker before running the full suite because other tests
temporarily create overdue rows in the development database.

The default Compose stack leaves the worker off. Apply existing migrations
first, then start the optional service. It connects to PostgreSQL directly
and does not use Redis.

```powershell
uv run --locked alembic upgrade head
docker compose --profile maintenance up -d --build expiry
docker compose --profile maintenance ps expiry
docker compose --profile maintenance logs --tail 20 expiry
docker compose --profile maintenance stop expiry
```

The same script can run directly from the repository. Choose a single pass
or a polling process. Use Ctrl+C to stop a foreground poller.

```powershell
uv run --locked python scripts/expire_holds.py --once
uv run --locked python scripts/expire_holds.py --batch-size 100 --poll-seconds 1
```

| Setting | Default | Allowed range |
| --- | ---: | --- |
| `SLOTGUARD_EXPIRATION_BATCH_SIZE` | 100 | 1 to 1,000 rows per table per transaction |
| `SLOTGUARD_EXPIRATION_POLL_SECONDS` | 1 | Greater than 0 and at most 60 seconds |

## Why overlapping workers are safe

Each transaction locks eligible rows in deadline order, breaking ties by
primary key. Each query uses PostgreSQL's `statement_timestamp()` as its
cutoff. The first statement changes due holds and lets the existing trigger
set `resolved_at`. The second removes response records whose independent
retry window has elapsed. The two changes commit together. A failed batch
rolls back while earlier committed batches remain durable.

`FOR UPDATE SKIP LOCKED` lets another worker process different rows while a
confirmation, cancellation or cleanup transaction owns a row lock.
A skipped row may remain due until a later poll. A long-held lock can
delay cleanup indefinitely. A zero count means this pass found no unlocked
work. It cannot establish that the queue is empty.

A pass continues while either query fills its batch. The one-shot command
logs the committed counts and exits. The poller logs nonempty passes and
sleeps between passes. Each process uses at most one PostgreSQL connection.
A database error exits the process. Compose retries failed starts or runs
up to the configured restart limit. Inspect the service logs if it stops.
After a restart the worker discovers pending work from PostgreSQL without
a saved cursor.
