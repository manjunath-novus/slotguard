# Changelog

## 1.0.0 — 2026-12-30

First stable local release candidate for the assigned-seat concert workflow.

### Included

- FastAPI app factory, typed settings, structured logs and reproducible uv/Docker setup.
- PostgreSQL-backed registration, Argon2id passwords, revocable bearer sessions and role checks.
- Concert catalogue, cursor pagination, seat management and optimistic inventory updates.
- Transactional holds, per-seat locking and a partial unique index enforcing one active claim.
- Owner-only resolution, deadline enforcement, idempotency records and retry-safe terminal transitions.
- Restart-safe PostgreSQL expiry worker and bounded batch processing.
- Redis availability caching, invalidation and per-account admission budgets with fallback.
- Health probes, Prometheus HTTP metrics, automated contention tests and controlled Locust workloads.
- PostgreSQL plan analysis and an optimized busy-seat check after locking.
- Architecture diagrams, decision records, operations guide and versioned release demonstration.

### Upgrade and verification

Existing installations should run `uv run --locked alembic upgrade head`.
The schema head remains `0005_idempotency_keys`; this release introduces no
additional migration. Python 3.12 is the tested runtime.

See [performance evidence](docs/postgres-performance.md) for measured local
results and limitations, and [release instructions](docs/release.md) for the
acceptance gate. This project does not implement payments, refunds or
atomic multi-seat orders, and has not been certified for public production use.
