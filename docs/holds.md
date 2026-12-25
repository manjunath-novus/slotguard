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
changing this value. No schema change is needed after 0004_seat_version.

GET /api/v1/reservations/{reservation_id} returns 200 and the stored
reservation for its owner. Both routes send Cache-Control: no-store.

| HTTP | Application code | Meaning |
|---|---|---|
| 401 | unauthorized | Missing, expired or revoked session |
| 404 | event_not_found, seat_not_found | Unknown event or seat outside that event |
| 404 | reservation_not_found | Missing reservation or another user's reservation |
| 409 | seat_disabled, event_started | Inventory closed |
| 409 | seat_taken | Active claim exists, even for the same account |
| 422 | invalid_request | Invalid IDs or extra fields, including owner or deadline |
| 503 | reservation_busy | Pool timeout, lock timeout, deadlock or serialization failure on write |

## Transaction boundary

The service uses one request-local session at PostgreSQL's default READ
COMMITTED isolation level. All steps below share one transaction.

1. Lock the session and event FOR SHARE. Other readers can continue.
   Logout and event edits must wait for these locks.
2. Lock the seat FOR UPDATE, matching both event and seat. Locking only
   existing reservations would leave nothing to lock on the first claim.
3. Sample clock_timestamp() after the wait. Reject an expired session,
   a concert that has started or a disabled seat.
4. Mark an overdue HELD row EXPIRED. Insert its replacement in the same
   transaction. The partial unique index covers HELD and CONFIRMED only.
   ON CONFLICT targets that index. Unexpected constraint failures propagate.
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
    B->>DB: Try insert after obtaining lock
    DB-->>B: No row returned (409)
  else A rolls back
    B->>DB: Insert and commit
    DB-->>B: Commit succeeds (201)
  end
```

The two-second lock timeout applies per lock acquisition. Contention can
return 503 instead of a false seat conflict. The existing pool has a
three-second checkout timeout. Neither Redis nor an in-memory lock
decides a winner. No automatic client retries are implemented.

## Limits and tests

Reads report persisted state. A quiet seat can show HELD past its deadline
until a new attempt or an [owner command](resolution.md) marks it EXPIRED.
Background cleanup and response replay by idempotency key are separate work.
If a connection fails after commit, repeating hold creation may return 409.
Do not assume a failed network response means no row was committed.

Run against the local migrated development database.

```powershell
uv run --locked pytest tests/unit/test_holds.py tests/integration/test_holds.py -v
```

The tests query committed rows from separate sessions, inject a failure
after inserting a replacement, verify owner isolation and force a real
lock timeout. A 503 is followed by a successful retry after lock release.
