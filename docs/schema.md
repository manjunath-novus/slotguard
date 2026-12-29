# Concert inventory

A seat represents a single admission to one concert. Two performances at
the same venue have different seat rows. A reservation points to a
seat ID, so the event can be found without storing a second event ID.

```mermaid
erDiagram
    EVENTS ||--o{ SEATS : offers
    SEATS ||--o{ RESERVATIONS : records
    USERS ||--o{ RESERVATIONS : owns
    USERS ||--o{ ACCESS_SESSIONS : authenticates
    USERS ||--o{ IDEMPOTENCY_KEYS : scopes
    ACCESS_SESSIONS {
        bytea token_digest PK
        uuid user_id FK
        timestamptz created_at
        timestamptz expires_at
    }
    IDEMPOTENCY_KEYS {
        uuid user_id PK, FK
        varchar operation PK
        varchar key PK
        bytea request_hash
        jsonb response_body
        timestamptz created_at
        timestamptz expires_at
    }
    RESERVATIONS {
        uuid id PK
        uuid seat_id FK
        uuid user_id FK
        varchar status
        timestamptz held_at
        timestamptz expires_at
        timestamptz resolved_at
        boolean requires_enabled
    }
    EVENTS {
        uuid id PK
        varchar title
        varchar venue
        timestamptz starts_at
    }
    SEATS {
        uuid id PK
        uuid event_id FK
        varchar label
        boolean is_enabled
        integer version
    }
    USERS {
        uuid id PK
        varchar email UK
        text password_hash
        varchar role
        timestamptz created_at
    }
```

## Decisions in revision 0001_inventory

- PostgreSQL supplies UUIDs and account creation timestamps. Store instants
  with time zones. The event API requires an explicit UTC offset on input.
- Store one lower-case account email without whitespace. Normalize it before
  insertion. Full email validation, password hashing and permissions belong
  to the authentication layer. New accounts default to USER.
- The unique key on (event_id, label) also supports ordered seat lookup
  within one event. A-01 is valid once per performance. Uppercase letters,
  digits and single separating hyphens are allowed. A1 and A-01 are distinct.
- The (starts_at, id) index supports a stable event list when times tie.
- is_enabled controls administrative sale eligibility. A disabled seat
  cannot be sold by the future service. No stored availability counter
  needs to be kept in sync with reservation records.
- A foreign key blocks removing an event that still owns seats.

## Verification

Run `uv run --locked alembic upgrade head` and `uv run --locked alembic check`
against a local development database. Run
`uv run --locked pytest tests/integration/test_inventory.py -q`.
These tests roll back their transactions. Test downgrades only against
disposable databases because reversing the revision drops its tables.

## Reservation history in revision 0002_reservations

```sql
CREATE UNIQUE INDEX uq_reservations_active_seat
ON reservations (seat_id)
WHERE status IN ('HELD', 'CONFIRMED');
```

A unique constraint on seat_id alone would reject a new hold after
cancellation. Including status in a composite unique key would allow
one HELD and one CONFIRMED row simultaneously. The partial index covers
both active states with one key and excludes closed holds.

```mermaid
stateDiagram-v2
    [*] --> HELD
    HELD --> CONFIRMED : before deadline
    HELD --> CANCELLED : before deadline
    HELD --> EXPIRED : at or after deadline
```

AVAILABLE is derived from enabled inventory with no active claim. The
trigger compares OLD and NEW, preserves the seat, owner and hold terms
and timestamps the decision using PostgreSQL clock_timestamp(). This
checks the wall clock even after waiting in a transaction. These rules
cover inserts and updates. Database permissions must separately restrict
deletion. In this version cancellation applies to unconfirmed holds only.
Refunds or reversals of confirmed bookings would need a separate policy.

The passage of time cannot remove an index entry. An overdue HELD row
still blocks a new claim until the service or worker explicitly marks it
EXPIRED. The partial (expires_at, id) index supports due-hold scans. The
other indexes support owner and seat history, including closed rows.

## Idempotency records in revision 0005_idempotency_keys

The composite primary key `(user_id, operation, key)` scopes a command key
to its owner and operation. A SHA-256 request hash rejects changed payloads.
The JSONB response is committed with the hold, so duplicate requests replay
the original reservation ID and timestamps. The expiry worker deletes rows
after their configured retention period.

## Two writers

```mermaid
sequenceDiagram
    participant A as Writer A
    participant DB as PostgreSQL
    participant B as Writer B
    A->>DB: Insert HELD for seat S
    B->>DB: Insert HELD for seat S
    A->>DB: Check pg_blocking_pids for B
    DB-->>A: A is blocking B
    alt A commits
        A->>DB: COMMIT
        DB-->>B: Unique violation 23505
        B->>DB: ROLLBACK
    else A aborts
        A->>DB: ROLLBACK
        DB-->>B: Insert accepted
        B->>DB: COMMIT
    end
```

A fresh observer session must find exactly one HELD row and the expected
user ID. The test waits for a real blocking relationship and has a timeout.
It exercises two SQL transactions on separate connections. It does not
measure throughput or prove the [100-client HTTP scenario](hold-race.md).

The [hold service](holds.md) locks the seat row, checks sale eligibility and
expires an overdue hold before attempting a replacement. A live claim found after locking
returns seat_taken. If the lookup misses a competing insert, only a conflict
on this specific index maps to the same error.
Alembic comparison does not validate trigger logic. Run the lifecycle tests
after editing migration SQL.

## Session storage in revision 0003_access_sessions

Each access session stores a 32-byte token digest as the primary key. User
deletion cascades to sessions, while reservations continue to restrict user
deletion. The user_id index supports per-user lookups. The expires_at index
supports future cleanup. Expired rows are rejected at read time even if
cleanup has not run. See [authentication](authentication.md).

## Enabled seats in revision 0004_seat_version

The seat editing API increments seats.version on every accepted edit.
The update matches event_id, seat ID and expected_version in one statement.
This detects stale client edits even if a seat is toggled off and back on
between the read and the write. A direct SQL maintenance operation must
also increment the version if it changes administrative state.

The partial unique index still limits active reservations per seat. A second
rule forbids an active reservation and a disabled seat from coexisting.

| Reservation status | Generated requires_enabled | Composite foreign key |
|---|---|---|
| HELD or CONFIRMED | true | Must find (seat_id, true) in seats |
| CANCELLED or EXPIRED | NULL | MATCH SIMPLE skips the composite check |

A unique key on seats(id, is_enabled) backs this second foreign key. The
original foreign key on seat_id still protects historical rows. PostgreSQL
coordinates both write orders. An active hold prevents disabling the seat,
and disabling first prevents a new hold. The migration costs an additional
index and stored generated column. On a large populated database, plan for
table locks, rewriting reservation rows and validating existing references.

Before upgrading a database with imported rows, check for existing conflicts.

```sql
SELECT s.id, r.status
FROM seats AS s JOIN reservations AS r ON s.id = r.seat_id
WHERE NOT s.is_enabled AND r.status IN ('HELD', 'CONFIRMED');
```

The query should return zero rows. Investigate conflicts before migration.
Downgrading removes the new guard and discards all seat versions. Only test
downgrades on a disposable database.
