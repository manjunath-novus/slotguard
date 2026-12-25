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
is state-based retry safety for a known reservation ID. It does not replay
hold creation or implement an Idempotency-Key store.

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
