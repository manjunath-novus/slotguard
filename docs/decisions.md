# Architecture decision records

Status for each decision: accepted for the local SlotGuard release.

## ADR 001 — PostgreSQL owns inventory allocation

**Context.** Two clients may observe the same available seat; processes and
caches can restart.

**Decision.** PostgreSQL is authoritative. A partial unique index allows at
most one HELD or CONFIRMED reservation per seat. Keep constraints, triggers
and transaction boundaries at the persistence layer.

**Alternatives.** In-memory mutexes fail across processes. Redis-only locks
introduce a separate lease authority and failure boundary. An unguarded
read-then-write can double book.

**Consequences.** Allocation requires the database to be available; hot seats
serialize. Post-commit Redis invalidation does not affect correctness.
Validation: [row races and schema](schema.md#two-writers).

## ADR 002 — READ COMMITTED with targeted locks

**Context.** Reads of availability are frequent; writes contend for individual
seats and administrators can edit seat status.

**Decision.** Use short READ COMMITTED transactions with seat row locks and a
fresh active-claim read after waiting. Use a version predicate for seat
edits. Keep the unique index as the backstop.

**Alternatives.** A global lock unnecessarily serializes unrelated seats.
SERIALIZABLE can provide stronger transaction isolation but may introduce
serialization failures and retry work. Pure optimistic booking conflicts
still need a database constraint and may attempt unnecessary writes.

**Consequences.** Explicit lock ordering and post-wait deadline checks are
required. A contested seat can time out. Return 503 for transient admission
and reservation contention errors rather than mislabeling them as 409.
Validation: [holds](holds.md), [resolution](resolution.md),
[query profiling](postgres-performance.md).

## ADR 003 — Commit idempotency and the hold together

**Context.** A client can lose the response after PostgreSQL committed a hold.

**Decision.** Scope a key to user and operation; compare a hash of the
validated request. Store the first successful JSON response in the same
transaction. A repeated identical request replays the response; a different
payload with that key conflicts. Confirmation and cancellation use terminal
state for retry safety.

**Alternatives.** A separate Redis record creates a dual-write failure
boundary. Deduplicating only by user and seat cannot distinguish new requests
after an earlier hold ended.

**Consequences.** Extra storage and a lock on duplicated keys. Retain records
for a configured window and expire them separately from reservations. The
replay is historical; retrieve current state with GET.
Validation: [idempotency contract](holds.md#idempotent-hold-retries).

## ADR 004 — Redis is useful but optional

**Context.** Frequent availability reads can load PostgreSQL; abusive hold
attempts increase contention.

**Decision.** Cache bounded public summaries and enforce per-account hold
budgets in Redis. Use guarded fill markers and invalidate after commit.
Bypass on outage. PostgreSQL decides every allocation.

**Alternatives.** Always query PostgreSQL (simpler and consistent reads, more
aggregate work). Fail closed on Redis outages (stronger admission
enforcement, lower reservation availability).

**Consequences.** Summaries can be briefly stale. Admission is temporarily
unlimited during a Redis failure. No credentials or private customer
identifiers are included in cached summaries.
Validation: [availability cache](availability.md), [rate limit](hold-rate-limit.md).

## ADR 005 — Poll deadlines in PostgreSQL

**Context.** A hold expires even if clients stop making requests. A worker
can crash while changing records.

**Decision.** Derive work from due rows with indexed bounded batches and
FOR UPDATE SKIP LOCKED. Commit each batch. API writes independently check
deadlines; cleanup is not required for deadline correctness.

**Alternatives.** An in-process timer is lost when the API restarts. Redis
key expiration notifications or an external queue would add a second
delivery and recovery mechanism.

**Consequences.** Cleanup latency depends on the poll interval and locked
rows; a skipped row needs another pass. Overdue rows still occupy the active
index until a transition. Worker restart can recover by querying the
database again.
Validation: [expiry worker](expiry-worker.md).
