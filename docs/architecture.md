# SlotGuard system architecture

## Responsibility boundaries

A modular FastAPI application and an optional worker share one PostgreSQL
database. No network hop separates route handlers from business logic.

| Layer | Responsibility | Source |
| --- | --- | --- |
| API | Parse requests, validate inputs, map domain outcomes to HTTP | `src/slotguard/api/` |
| Services | Own transaction boundaries, authorization, deadlines and cache coordination | `src/slotguard/services/` |
| Repositories | SQL queries, row locks, conditional writes | `src/slotguard/repositories/` |
| Database | Persistent invariants, relational integrity, independent concurrency arbitration | `src/slotguard/db/`, `migrations/` |
| Cache | Short-lived public summary with guarded publication | `src/slotguard/cache/` |
| Worker | Expire due holds and idempotency records in bounded transactions | `scripts/expire_holds.py` |

The factory owns an async SQLAlchemy engine and Redis client per process.
A request gets its own AsyncSession; never share that session across concurrent
tasks. The development Compose API uses one Uvicorn worker. Configure pool
limits consistently with available PostgreSQL capacity before scaling.

## Data model

```mermaid
erDiagram
    USERS ||--o{ ACCESS_SESSIONS : authenticates
    USERS ||--o{ RESERVATIONS : owns
    USERS ||--o{ IDEMPOTENCY_KEYS : scopes
    EVENTS ||--o{ SEATS : contains
    SEATS ||--o{ RESERVATIONS : history
    USERS {
        uuid id PK
        string email UK
        string password_hash
        string role
    }
    EVENTS {
        uuid id PK
        datetime starts_at
    }
    SEATS {
        uuid id PK
        uuid event_id FK
        string label
        boolean is_enabled
        int version
    }
    RESERVATIONS {
        uuid id PK
        uuid seat_id FK
        uuid user_id FK
        string status
        datetime held_at
        datetime expires_at
        datetime resolved_at
        boolean requires_enabled
    }
    ACCESS_SESSIONS {
        bytes token_digest PK
        uuid user_id FK
        datetime expires_at
    }
    IDEMPOTENCY_KEYS {
        uuid user_id PK,FK
        string operation PK
        string key PK
        bytes request_hash
        json response_body
        datetime expires_at
    }
```

The diagram omits non-key metadata and index definitions. The number of
historical reservations per seat can grow. The partial unique index
`uq_reservations_active_seat` restricts only HELD and CONFIRMED rows to one
per seat. The generated requires_enabled column and composite foreign key
prevent disabling seats with active claims. See [schema details](schema.md).

## Lifecycle

```mermaid
stateDiagram-v2
    [*] --> HELD: claim commits
    HELD --> CONFIRMED: owner confirms before deadline
    HELD --> CANCELLED: owner cancels before deadline
    HELD --> EXPIRED: deadline enforcement
    CONFIRMED --> [*]
    CANCELLED --> [*]
    EXPIRED --> [*]
```

AVAILABLE and DISABLED are derived seat states, never stored reservation
statuses. An enabled seat with no active claim is AVAILABLE. An expired
deadline alone does not remove the HELD row from the index. Confirmation
at or after expiry fails; the API or worker transitions the row to EXPIRED.
Cancelling or expiring a hold permits a new reservation ID without deleting
history. Confirmed bookings remain allocated.

## Competing holds

```mermaid
sequenceDiagram
    participant A as Customer A
    participant B as Customer B
    participant API as SlotGuard API
    participant PG as PostgreSQL
    A->>API: Hold seat
    API->>PG: A locks seat
    B->>API: Hold same seat
    API->>PG: B requests seat lock
    Note over API,PG: B waits
    API->>PG: A inserts active claim
    PG-->>API: A commits
    API-->>A: 201 HELD
    PG-->>API: B obtains seat lock
    API->>PG: B reads active claim and clock
    PG-->>API: Existing live hold
    API-->>B: 409 seat_taken
```

At READ COMMITTED, B's next statement observes the committed claim after
acquiring the lock. If A rolls back, B can take the seat. Transactions lock
the session and event before the seat, then any relevant reservation row.
Optional idempotency key claiming occurs before acquiring inventory locks.
An expiry worker only locks due reservation and retry-record rows with
SKIP LOCKED. The database clock and triggers enforce deadlines even when a
request waits. Lock, deadlock, serialization and pool contention errors on
reservation writes are retryable 503 outcomes. Do not treat these as seat
conflicts or successful experiments.

## Correctness and failure boundaries

| Concern | Mechanism |
| --- | --- |
| Double booking | Row lock plus partial unique index and targeted ON CONFLICT |
| Lost administrator update | Optimistic version predicate, stale version returns 409 |
| Repeated successful hold | User and operation scoped idempotency key stores response in the same transaction |
| Opposite resolution commands | Lock seat then reservation, check deadline, one terminal transition |
| Worker restart | Bounded PostgreSQL transactions discover due rows after restart |
| Stale availability | TTL, guarded cache fills, post-commit invalidation, writes always verify PostgreSQL |
| Redis outage | Cache bypass and fail-open hold admission; database rules still apply |

The system is deliberately consistent for inventory allocation. It tolerates
temporary inconsistency of public availability summaries. A cache hit is not
a reservation. Database unavailability means the engine cannot safely
allocate inventory.

## Deployment limits

- Local demonstration only. No TLS termination, external identity provider,
  public deployment or real payment integration is configured.
- Authentication uses Argon2id password hashes and hashed opaque bearer
  tokens with role checks on each request. Login throttling, email
  verification, password recovery and session cleanup remain future work.
- Redis admission is per account and deliberately fails open. A separate
  edge limit would be needed against public abuse. A missed cache deletion
  can expose stale counts until TTL expiration.
- PostgreSQL is a single primary in Compose, with no HA, failover,
  tested backup/restore policy or read replicas. Add those before a
  production rollout, and design migrations with backward compatibility.
- Horizontal API replicas can use the same PostgreSQL and Redis, but pool
  capacity, isolation, lock contention, readiness routing and a multi-worker
  metrics strategy must be measured and configured. The local pool allows
  5 pooled plus 5 overflow connections per process by default. Workers and
  migrations require additional connections.
- One seat per hold. Group booking would need ordered multi-row locks,
  all-or-nothing allocation and a revised idempotency contract. Confirmation
  is terminal; refunds and ticket fulfillment need a separate workflow.
- The local experiment measures defined workloads, not capacity under real
  traffic. Add sustained and mixed-operation tests, alternate test versions,
  and control machine utilization before extrapolating results.

[Architecture decisions](decisions.md) record the chosen trade-offs.
