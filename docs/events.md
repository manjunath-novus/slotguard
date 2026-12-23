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
