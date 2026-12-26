# Confirm or cancel a concert hold

Only the owner may resolve a hold. An administrator has no override.
Confirmation is a simulated booking with no payment or external side effect.
Cancellation releases an unconfirmed hold. Reversing a confirmed booking
would need a separate refund policy.

## Two commands

Send the owner's bearer token. The URL identifies the command and the
reservation. No request body is needed. Both successful commands return the
same reservation representation as GET, with the original ID and a database
resolution timestamp. Responses use Cache-Control: no-store.

- POST /api/v1/reservations/{reservation_id}/confirm
- POST /api/v1/reservations/{reservation_id}/cancel

| Stored state when locked | Confirm | Cancel |
|---|---|---|
| HELD before deadline | 200 CONFIRMED | 200 CANCELLED |
| HELD at or after deadline | 409 hold_expired | 409 hold_expired |
| EXPIRED | 409 hold_expired | 409 hold_expired |
| CONFIRMED | 200 existing confirmation | 409 reservation_resolved |
| CANCELLED | 409 reservation_resolved | 200 existing cancellation |

An invalid session receives 401. A missing reservation and a different
owner's reservation produce the same 404. A malformed UUID receives 422.
A lock timeout, deadlock, serialization failure or pool timeout returns
503 reservation_busy. Use GET to reconcile an uncertain network result.

Repeated identical commands read the terminal row without issuing a second
update. Its resolved_at stays unchanged even after the old deadline. This
is state-based retry safety for a known reservation ID. Hold creation uses
a separate [idempotency key](holds.md#idempotent-hold-retries).

## Transaction design

1. Lock the bearer session FOR SHARE. Resolve the seat through an
   owner-filtered join and lock only that seat FOR UPDATE.
2. Lock the matching reservation FOR UPDATE in a fresh statement. Use
   READ COMMITTED so a waiter sees the preceding writer's committed state.
   The lock order follows hold creation, which also takes the seat before
   touching reservation rows.
3. Read clock_timestamp() after the locks and recheck the session deadline.
   A HELD row whose deadline has passed becomes EXPIRED. Return 409 only
   after that transaction commits. Raising inside the transaction would
   roll back the expiration.
4. Before the deadline, update the HELD row inside a savepoint. The existing
   database trigger independently checks its own clock and sets resolved_at.
   If time crosses the deadline between the two checks, roll back just
   the failed update and expire the hold while retaining the outer locks.
   This fallback matches SQLSTATE 23514 and the exact trigger message from
   revision 0002. If that message changes, update the handler and test.
   Other integrity failures propagate and roll back the entire transaction.
5. Return the committed result. CONFIRMED remains in the partial unique
   index. CANCELLED and EXPIRED leave it, so the enabled seat can be held
   again under a new ID. Replaying an old cancellation cannot release a
   replacement hold.

## Local verification

Keep the API and tests on the same local development database. The existing
schema at 0004_seat_version already enforces these transitions.

```powershell
uv run --locked alembic current
uv run --locked alembic check
uv run --locked pytest tests/integration/test_resolution.py -v
```

Review the stored outcome through a fresh session. Tests cover retries,
opposite actions, revoked sessions after logout, access by an unrelated
administrator, forced rollback and the deadline crossing inside PostgreSQL.

## Reproduce the races

With the local services healthy and migrations applied, keep the default
300-second TTL. Use --port to override API port 8010.

```powershell
uv run --locked pytest tests/integration/test_resolution_race.py -v
uv run --locked python scripts/race_resolution.py
```

The script registers and logs in a synthetic customer, creates one concert
with three seats and places holds through HTTP. It releases the following
commands from a barrier, one group per seat.

| Concurrent commands on one ID | Expected HTTP results | Committed state |
|---|---|---|
| Confirm and cancel | One 200, one 409 reservation_resolved | One winner, either state |
| Ten confirmations | Ten matching 200 responses | One CONFIRMED row |
| Ten cancellations | Ten matching 200 responses | One CANCELLED row |

A fresh PostgreSQL session verifies the only row, its ID, owner and resolution
timestamp. The check reads the owner view and public seat map, then asks for
another hold. It expects 409 seat_taken after confirmation or 201 with a new
ID after cancellation. The script deletes only its synthetic fixtures on
exit. A forced kill can interrupt cleanup. Inspect the printed event UUID
before investigating any leftovers.

### Why test both orders separately?

A barrier does not force a particular winner. The integration tests pause
one writer after it has updated the row. They observe a real wait with
pg_blocking_pids before allowing commit or injecting a rollback. They repeat
this for each first command. Commit preserves the first result. Rollback
allows the waiting writer to win. Another test holds the seat lock across a
real deadline and verifies that the waiter commits EXPIRED.

```mermaid
sequenceDiagram
    participant A as Confirm
    participant P as PostgreSQL
    participant B as Cancel
    A->>P: Lock seat and reservation
    A->>P: Update HELD to CONFIRMED
    B->>P: Request same seat lock
    Note over P,B: Wait for the first transaction
    alt Confirm commits
        P-->>A: 200 CONFIRMED
        P-->>B: 409 reservation_resolved
    else Confirm rolls back before deadline
        B->>P: Lock and cancel the hold
        P-->>B: 200 CANCELLED
    end
```

### Optional local Redis outage

Use a disposable development stack. Redis is ephemeral. This exercise
stops only the local project's Redis service and restarts it on exit.

```powershell
docker compose stop redis
if ($LASTEXITCODE -ne 0) { throw "Redis stop failed" }
try {
    uv run --locked python scripts/race_resolution.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Degraded race failed" }
} finally {
    docker compose up -d --wait redis
}
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

For a two-worker comparison, leave PostgreSQL and Redis running. Start
a second API on a free loopback port in one terminal and run the script
from another. End the temporary API with Ctrl+C.

```powershell
uv run --locked uvicorn slotguard.main:create_app --factory --workers 2 --host 127.0.0.1 --port 8011
# Second terminal
uv run --locked python scripts/race_resolution.py --port 8011
```

CI runs the healthy API scenario. These checks exercise correctness under
contention. They do not establish sustained throughput.
