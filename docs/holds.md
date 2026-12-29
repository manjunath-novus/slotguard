# Temporary concert seat holds

Use the default /api/v1 prefix and an Authorization header with a bearer token.
The administrator creates an event and seats. Any signed-in customer may
hold one seat per request. The server chooses the owner and deadline.

## API contract

POST /api/v1/reservations

```json
{
  "event_id": "aa6b4001-2aa8-432e-8498-1aed17804bb0",
  "seat_id": "d0cdeeaf-389e-4265-b658-99002ed30351"
}
```

Replace both example IDs with values from the events and seats endpoints.
A successful request returns 201 with id, seat_id, status HELD, held_at,
expires_at and a null resolved_at. Both timestamps include an offset.
SLOTGUARD_HOLD_TTL_SECONDS accepts 1 through 3600 and defaults to 300.
The deadline cannot exceed the concert start. Restart the API after
changing this value. Apply migration 0005_idempotency_keys before using keys.

GET /api/v1/reservations/{reservation_id} returns 200 and the stored
reservation for its owner. Both routes send Cache-Control: no-store.

| HTTP | Application code | Meaning |
|---|---|---|
| 401 | unauthorized | Missing, expired or revoked session |
| 404 | event_not_found, seat_not_found | Unknown event or seat outside that event |
| 404 | reservation_not_found | Missing reservation or another user's reservation |
| 409 | seat_disabled, event_started | Inventory closed |
| 409 | seat_taken | Active claim exists, even for the same account |
| 409 | idempotency_key_reused | Key was previously used with a different payload |
| 422 | invalid_request | Invalid IDs or extra fields, including owner or deadline |
| 429 | hold_rate_limited | Account budget exhausted. Wait for Retry-After in seconds. |
| 503 | reservation_busy | Pool timeout, lock timeout, deadlock or serialization failure on write |

## Transaction boundary

[Hold admission](hold-rate-limit.md) runs before the transaction below.
It uses a separate, completed identity read and a Redis counter when enabled.
An admitted replay still consumes an attempt. Receiving a 429 does not
create or modify a hold or record a new idempotency key.

The service uses one request-local session at PostgreSQL's default READ
COMMITTED isolation level. All steps below share one transaction.

1. Lock the session and event FOR SHARE. Other readers can continue.
   Logout and event edits must wait for these locks.
2. Lock the seat FOR UPDATE, matching both event and seat. Locking only
   existing reservations would leave nothing to lock on the first claim.
3. In a new statement, read the active claim and clock_timestamp() together.
   At READ COMMITTED this sees the previous lock holder's commit. Validate the
   session, event start and seat status before returning any claim conflict.
4. Return seat_taken immediately for a live HELD or CONFIRMED row. Expire
   only a due HELD row. Try the insert for a free or reclaimed seat. The
   partial unique index still decides concurrent insert conflicts through
   ON CONFLICT. Unexpected constraint failures propagate.
5. Commit before FastAPI sends 201. A failed replacement rolls back the
   expiry too. A later request can try again without losing the old record.

```mermaid
sequenceDiagram
  participant A as Customer A
  participant DB as PostgreSQL
  participant B as Customer B
  A->>DB: Lock seat
  B->>DB: Lock same seat
  Note over B,DB: B waits for A
  A->>DB: Insert hold
  alt A commits
    DB-->>A: Commit succeeds (201)
    B->>DB: Read current claim after lock
    DB-->>B: Live hold found (409)
  else A rolls back
    B->>DB: Read empty claim, insert and commit
    DB-->>B: Commit succeeds (201)
  end
```

The two-second lock timeout applies per lock acquisition. Contention can
return 503 instead of a false seat conflict. The pool now allows five seconds per checkout by default.
SLOTGUARD_DB_POOL_TIMEOUT_SECONDS controls this wait. Neither Redis nor an in-memory lock
decides a winner. The API does not retry requests automatically; a client may
retry safely when it supplies the same idempotency key.

## Limits and tests

Reads report persisted state. A seat may show HELD past its deadline while
the [cleanup worker](expiry-worker.md) is delayed. A new attempt or an
[owner command](resolution.md) can also mark it EXPIRED.
If a connection fails after commit, retry with the same idempotency key to
recover the original 201 response. Without a key, repeating hold creation may
return 409. Do not assume a failed network response means no row was committed.

## Idempotent hold retries

Send `Idempotency-Key` with `POST /api/v1/reservations`. The key is scoped to
the authenticated user and operation and accepts 1 to 128 characters. The
default retention is 24 hours; configure it with
`SLOTGUARD_IDEMPOTENCY_TTL_SECONDS` (60 seconds through 7 days).

The first successful request stores the JSON response in PostgreSQL in the
same transaction as the reservation. Repeating the same key and request body
returns the original 201 response, including the same reservation ID and
timestamps, and adds `Idempotency-Replayed: true`. Reusing a key with a
different event or seat returns 409 `idempotency_key_reused`. A request that
fails before commit rolls back its key claim, so the client can retry it.

```http
POST /api/v1/reservations
Authorization: Bearer <token>
Idempotency-Key: checkout-3c521423-4f38-4f89-a7d0-00ac7044a816
Content-Type: application/json

{"event_id":"...","seat_id":"..."}
```

Omitting the header retains one-shot hold behavior. Redis does not participate
in idempotency correctness.

A replay returns the original HELD snapshot even after cancellation,
confirmation or expiry. GET the reservation for its current state. A replay
does not extend the hold. Use a new key for each new booking attempt.
Once retention ends, a request with the old key may create a new hold.
A 503 reservation_busy can occur during a lock wait. Retry the same key
and payload with backoff while the key is still valid.

Run against the local migrated development database.

```powershell
uv run --locked pytest tests/unit/test_holds.py tests/integration/test_holds.py tests/integration/test_idempotency.py -v
```

The tests query committed rows from separate sessions, inject a failure
after inserting a replacement, verify owner isolation and force a real
lock timeout. A 503 is followed by a successful retry after lock release.

Idempotency tests cover exact response replay, changed payload rejection,
rollback of failed key claims and simultaneous duplicate requests.
