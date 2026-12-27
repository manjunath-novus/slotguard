# Concert availability and Redis

Use `GET /api/v1/events/{event_id}/availability` for the counts on a concert
listing. The endpoint is public. It sends `Cache-Control: no-store` to HTTP
clients. The internal Redis entry contains no customer IDs, session tokens,
reservation IDs or idempotency keys.

An example response for a concert with eight assigned seats follows.

```json
{
  "event_id": "d8430906-9f4f-4578-b233-8a736aef4464",
  "as_of": "2026-12-27T08:00:00Z",
  "total": 8,
  "available": 4,
  "held": 2,
  "confirmed": 1,
  "disabled": 1
}
```

An unknown event returns 404. A started event returns 409. An open event
without seats has zero counts. As on the seat map, HELD reflects stored
state until the API or expiry worker releases the claim.

## What the response header means

| X-Availability-Cache | Work done |
| --- | --- |
| HIT | Redis returned a validated snapshot. No seat query ran. |
| MISS | One PostgreSQL aggregate populated a new Redis entry. |
| BYPASS | PostgreSQL answered without publishing, including during outages or busy fills. |

The aggregate joins only HELD and CONFIRMED reservations. The partial unique
index allows at most one matching claim per seat. One statement provides
a consistent snapshot, including the database time and earliest hold deadline.

## Why deleting a key alone is insufficient

A reader can fetch old counts, stall, and publish after another transaction
commits a hold and deletes the cache key. SlotGuard uses this protocol.

1. A reader issues Redis 7 `SET ... NX GET EX` with a random pending token.
   A missing entry grants permission to fill. A reader seeing a pending
   token queries PostgreSQL independently, without publishing.
2. The TTL starts before the query. The reader closes its read transaction
   before any more Redis calls. A Lua script replaces only its own token
   and preserves the original TTL with `KEEPTTL`.
3. A committed seat batch, status edit, new hold, confirmation, cancellation
   or API-side expiry deletes the event key, including any pending token.
   A failed transaction or a replay leaves valid counts alone.
4. A delayed reader can return its own earlier snapshot to its caller.
   Its publication fails if the token was deleted, replaced or expired.

The worker needs no Redis connection. The API declines to cache snapshots
when the earliest hold deadline or concert start falls inside the entire
TTL, or when an overdue HELD row is present. Pending markers for skipped
fills and errors expire automatically. A missed deletion, out-of-band SQL
write or process crash can leave a stale summary until its TTL elapses.
A stale count cannot authorize a booking. The detailed seat map and the
write path always use PostgreSQL.

## Run the demo

Use the default TTL and a migrated local Docker stack. The script creates
a unique test concert and account, checks counts before and after a hold
and cancellation, then removes its own rows.

```powershell
uv run --locked pytest -v tests/integration/test_availability.py
uv run --locked python scripts/check_availability.py
```

Expect MISS then HIT for each available count of 2, 1 and 2. If the API
uses another port, pass `--port`. To check fallback in an isolated local
stack, stop Redis, run the same command with `--expect-degraded`, and start
Redis again. All six reads should show BYPASS. The integration tests also
simulate an unreachable Redis endpoint without stopping the shared service.

| Variable | Default | Meaning |
| --- | --- | --- |
| SLOTGUARD_AVAILABILITY_TTL_SECONDS | 3 | 0 disables the summary cache. Maximum 30. |
| SLOTGUARD_REDIS_OPERATION_TIMEOUT_MS | 150 | Budget for each optional Redis operation, from 10 to 1000 ms. |

Keep settings consistent across replicas. Key names include the environment,
database name, schema version and event UUID. Use a dedicated Redis instance
for each independent deployment. Use TTL expiry to retire entries. Avoid a
global flush. Caching trades a possible stale display for less aggregate
work. Measure the effect on throughput before making a performance claim.
