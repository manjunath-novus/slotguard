# Hold admission during a flash sale

A customer who repeatedly calls `POST /api/v1/reservations` can compete
for database connections and seat locks. SlotGuard applies a shared budget
before starting the seat transaction. The default policy accepts the first
30 attempts per authenticated account in a 60-second window.

Successful holds, conflicts and idempotent retries all consume an admission.
Invalid sessions do not create counters. A denied attempt never enters the
reservation transaction and never consumes an idempotency key. Lookups,
cancellation, confirmation and health endpoints do not use this budget.
The scope is deliberately narrow. This does not protect login or prevent
abuse across many accounts.

## Ordering and transaction boundaries

1. Resolve the bearer session in PostgreSQL and finish the read transaction.
   Use the authenticated user ID. A different session for the same account
   consumes the same budget. No bearer tokens or request keys go into Redis.
2. Run one Redis Lua script against a single account key. The first request
   sets the counter and expiry together. Subsequent admissions increment the
   counter without extending the window. When the budget is exhausted, return
   the remaining TTL rounded up to whole seconds. Denials do not extend it.
3. The normal hold transaction locks the session again. A logout between the
   two checks therefore prevents the hold. No Redis call waits inside that
   transaction, even when the limit service is inaccessible.

The extra identity read costs one PostgreSQL query on the normal path.
A fixed window permits a burst around its boundary. A sliding window or a
token bucket could smooth that burst if measurements justify the extra work.
The counter is independent of booking success. A rollback still costs an
attempt. A client timeout can leave an applied increment in Redis, so the
driver does not automatically retry ambiguous writes.

## Client contract

The rejection response uses HTTP 429, `Cache-Control: no-store` and a
positive integer `Retry-After` header in seconds.

```json
{
  "code": "hold_rate_limited",
  "message": "Too many hold attempts. Retry after the indicated delay."
}
```

Wait at least the suggested delay. For the same booking attempt, send the
same idempotency key and payload while the key is still valid. A replay can
return the original HELD snapshot after the actual hold has expired. Check
the reservation by ID for current state. A 409 seat_taken is an inventory
conflict. A 503 reservation_busy means the database could not complete the
write in time. Neither is a rate-limit rejection.

## Failure policy

If Redis rejects the command, times out or cannot be reached, the limiter
logs a warning and allows the attempt to proceed through PostgreSQL. A lost
counter after eviction or restart starts a fresh budget. This availability
trade-off leaves the database exposed to extra load. It is unsuitable for
billing or a hard quota. Session checks and the active-seat unique index
still apply. Watch bypass warnings, rejection counts and database pool waits.

| Setting | Default | Allowed |
| --- | ---: | --- |
| SLOTGUARD_HOLD_RATE_LIMIT | 30 | 0 disables checks, otherwise 1 through 10000 |
| SLOTGUARD_HOLD_RATE_WINDOW_SECONDS | 60 | 1 through 3600 |
| SLOTGUARD_REDIS_OPERATION_TIMEOUT_MS | 150 | 10 through 1000 |

Use the same settings and Redis instance on all replicas. The key includes
the environment, database name, operation, schema version and user ID.
Existing windows keep their original TTL after configuration changes.

## Local demonstration

Use the default settings and a fresh API build. The test suite uses unique
synthetic accounts. A second pool exercises the same counter from a separate
Redis client. Tests force an expiry only on keys they created.

```powershell
uv run --locked pytest -v tests/integration/test_hold_limit.py
uv run --locked python scripts/check_hold_limit.py
```

Expect 30 admissions with the same reservation ID, then 429 with Retry-After.
Another account gets 409 for the occupied seat. PostgreSQL has one row.
The demo removes its own fixtures. In an isolated Redis outage, add
`--expect-degraded`. The extra retry then returns the original 201.

## Database pressure

In a local 100-client test the added identity read occasionally timed out
waiting for a pooled connection. The API logs the admission and reservation
phases separately. The default per-checkout budget is now five seconds,
configurable with `SLOTGUARD_DB_POOL_TIMEOUT_SECONDS` (greater than 0 and
at most 30). This gives queued requests more time under a burst and can
increase tail latency. It adds no connections. The two-second SQL lock
timeout remains unchanged. A checkout failure is still a 503 and fails the
strict contention demo. Run load checks separately from the test suite.

Database connection establishment timeouts and pool checkout timeouts both
return HTTP 503 with the reservation_busy code. This prevents driver timeouts
from escaping as HTTP 500. The strict contention demo treats a 503 as a failed
request and should not count it as a seat conflict.
