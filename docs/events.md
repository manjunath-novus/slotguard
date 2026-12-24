# Concert catalogue

Use a local admin created with `uv run --locked python scripts/create_local_admin.py`
and sign in through the [authentication flow](authentication.md). In the local
Swagger UI, select Authorize and supply only the token. Keep tokens private.

## Create a concert

An administrator sends `POST /api/v1/admin/events` with a future start time.

```json
{
  "title": "Bengaluru Live",
  "venue": "Hall A",
  "starts_at": "2032-08-22T19:30:00+05:30"
}
```

The 201 response contains the event ID, title, venue and start instant.
Supply an explicit offset. UTC and local time with an offset can describe the
same instant. The service compares the start with the PostgreSQL clock.
A missing or expired token returns 401, a regular account gets 403 and a
bad payload or past start returns 422. Event creation is not idempotent.

## Browse upcoming concerts

- `GET /api/v1/events?limit=20` returns items and next_cursor. Anyone can
  browse. Use a limit from 1 to 100. Pass the last next_cursor back as the
  cursor query parameter until the server returns null.
- `GET /api/v1/events/{event_id}` returns a single event, even after it starts.
  An unknown ID returns 404.
- The list matches ix_events_starts_at_id. A seek on (starts_at, id) handles
  simultaneous starts, and reading one extra row tells us whether to offer
  another page. Each request sees a fresh database snapshot. A new event
  behind an existing cursor will appear only if the caller restarts the list.

## Transaction boundary

A write checks the session and current role under shared row locks, then
commits the change in the same transaction. A concurrent logout or role
update must wait if the write obtained those locks first. The service checks
expiry when authorizing the operation. The public reads do not lock seats.

Run `uv run --locked pytest tests/integration/test_events.py tests/unit/test_events.py -q`
after migration. Integration tests use synthetic rows on a local database.

## Seat inventory

Run `uv run --locked alembic upgrade head` before using the seat endpoints.
These routes use the default /api/v1 prefix. Replace the two ID placeholders
with the actual UUIDs from the event and seat responses.

### Add assigned seats

Send `POST /api/v1/admin/events/{event_id}/seats` as an administrator.

```json
{"labels": ["A-01", "A-02", "A-03"]}
```

A request accepts 1 to 500 distinct uppercase labels. Each label can contain
letters, numbers and separating hyphens, up to 32 characters. Duplicate or
invalid inputs return 422. A new seat is enabled at version 1.

The service sorts labels consistently to reduce lock order conflicts. A single
INSERT skips conflicts on the event and label constraint and returns new rows.
If the returned count is short, the service raises an error before commit.
This rolls back every insertion from that request. HTTP 409 with
seat_label_conflict means none of the batch was added.

### Read the seat map

`GET /api/v1/events/{event_id}/seats?limit=50` returns items and next_after.
Pass a non-null next_after as the next after parameter. The maximum page size
is 200. Labels use database text ordering. Zero-pad numbers for consistent
display. An unknown concert returns 404. Seat operations return 409 once the
concert has started, evaluated at the event check.

A seat page uses one event check and one bounded join against active claims.
The query count does not grow with the number of rows in the page. The public
response omits the reservation owner and reservation ID. The map is a snapshot.
It provides no guarantee that a later hold will succeed.

- AVAILABLE means enabled without an active reservation.
- DISABLED means the administrator closed the seat.
- HELD and CONFIRMED reflect the active reservation.
- An overdue hold still blocks until a transaction marks it EXPIRED.
  A [new hold attempt](holds.md) can reclaim it. Reads do not expire holds.

### Enable or disable a seat

Send `PATCH /api/v1/admin/events/{event_id}/seats/{seat_id}` with the
current version from the seat map.

```json
{"is_enabled": false, "expected_version": 1}
```

The first matching update returns 200 and version 2. Another writer using
version 1 receives 409 stale_version. Fetch the current row and reconsider
the intended change before retrying. A seat from a different event gets 404.
An attempt to disable an active claim returns 409 seat_in_use and leaves
both the seat and its version unchanged. See the [database rule](schema.md#enabled-seats-in-revision-0004_seat_version).

### Reproduce the checks

```bash
uv run --locked pytest -m concurrency -v
uv run --locked python scripts/check_inventory.py
```

The second command expects a local Compose API on port 8010. Supply
`--port` if changed. It creates a unique local user and concert, promotes
only the synthetic user, and checks the original data after a rejected batch.
It submits two version-1 PATCH requests, checks for one 200 and one 409,
then verifies the final rows over HTTP and through a new database session.
A finally block removes the synthetic data. A hard stop may leave test rows.
