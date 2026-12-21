# Concert inventory

A seat represents a single admission to one concert. Two performances at
the same venue have different seat rows. A reservation will point to a
seat ID, so the event can be found without storing a second event ID.

```mermaid
erDiagram
    EVENTS ||--o{ SEATS : offers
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
  with time zones. A later API will require an explicit UTC offset on input.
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
