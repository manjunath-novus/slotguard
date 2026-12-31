# SlotGuard — High-Concurrency Reservation Engine

[![SlotGuard CI](https://github.com/manjunath-novus/slotguard/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/manjunath-novus/slotguard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A concert seat reservation API that lets many customers compete for limited
inventory while PostgreSQL enforces at most one active claim per seat.

The project demonstrates transactional consistency, concurrency control,
idempotent commands, restart-safe expiration and measured performance.
It is designed for reproducible local evaluation. Confirmation simulates a
booking without charging money or issuing an actual ticket.

## Verified behavior

| Scenario | Observed result |
| --- | --- |
| 100 customers, 1 seat | 1 HTTP 201, 99 HTTP 409, one matching PostgreSQL owner |
| 100 customers, 10 seats | 10 HTTP 201, 90 HTTP 409, one matching owner per seat |
| Confirmation against cancellation | One 200, one 409; committed state and timestamp checked |
| Repeated confirmation or cancellation | Same successful response; no second transition |
| Redis outage | Live reservation races still verified against PostgreSQL |
| Worker interrupted before commit | Transaction rolled back; next worker expired the due hold |

The two 100-client [hold races](docs/hold-race.md) verify database rows
independently of HTTP responses. See [resolution races](docs/resolution.md#reproduce-the-races),
[expiry recovery](docs/expiry-worker.md#verify-recovery-without-touching-existing-holds)
and [authentication](docs/authentication.md) for additional tests. An unexpected
429, 503 or 5xx fails the strict reservation race.

## Architecture

```mermaid
flowchart TD
    C["Customers / administrators"] --> A["FastAPI"]
    A --> S["Services"]
    S --> R["SQLAlchemy repositories"]
    R --> P[("PostgreSQL")]
    S -. "Cache, admission" .-> D[("Redis")]
    W["Expiry worker"] --> P
    A --> M["Prometheus metrics"]
```

PostgreSQL holds inventory, identities, session digests, reservation history
and idempotency records. Requests get independent asynchronous sessions.
Redis provides an optional availability summary cache and per-account hold
budget. The expiry worker reads deadlines directly from PostgreSQL. It
can restart without a saved cursor.

Read the [architecture and diagrams](docs/architecture.md), [schema reference](docs/schema.md)
and [architecture decisions](docs/decisions.md) for the precise guarantees.

## Performance evidence

Windows local comparison, 29 December 2026. Each version ran the standard
Locust profile three times (20 clients, 600 reads and 200 hold attempts per
run). Figures are medians of per-run metrics.

| Metric | Baseline | Optimized | Change |
| --- | ---: | ---: | ---: |
| Throughput (requests/s) | 120.72 | 130.51 | +8.11% |
| Hold p95 (ms) | 329.400 | 255.838 | -22.33% |
| Hold p99 (ms) | 379.177 | 273.503 | -27.87% |
| Availability p95 (ms) | 87.783 | 65.500 | -25.38% |

A separate 20-client PostgreSQL service probe on Linux reduced SQL cursor
executions from 140 to 101 per one-seat burst (27.9%), with 1 winner and
19 conflicts in each completed burst. The same Linux environment had mixed
HTTP results, including lower median throughput and two aborted probes.
These sequential local experiments do not establish a production capacity
or latency guarantee.

See [the full analysis](docs/postgres-performance.md),
[raw Linux comparison](benchmarks/examples/hold-comparison.json) and
[reproducible workloads](docs/load-testing.md).

## Quick start

Requirements: Git, Python 3.12, uv, and Docker with Compose (Linux containers).
From the repository root:

```powershell
git clone https://github.com/manjunath-novus/slotguard.git
Set-Location slotguard
uv sync --locked
uv run --locked python scripts/init_env.py
docker compose config --quiet
docker compose up -d --build --wait postgres redis api
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked alembic check
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

The bootstrap creates private local credentials in `.env`. Keep these with
the existing database volume. Do not commit the file. Migrations must run
explicitly before using reservation endpoints. All published ports bind to
loopback. If occupied, override the API, database and Redis ports in `.env`
(defaults 8010, 55432 and 56379). Pass the chosen API port to demo scripts.

- [Concert booking web interface](http://127.0.0.1:8010/app/) — browse concerts, sign in and reserve, confirm or release seats. See [browser guide](docs/frontend.md).
- [Swagger UI](http://127.0.0.1:8010/docs) and [OpenAPI JSON](http://127.0.0.1:8010/openapi.json)
- [Readiness](http://127.0.0.1:8010/health/ready) and [metrics](http://127.0.0.1:8010/metrics)

For a host API with hot reload, start only PostgreSQL and Redis, apply
migrations, then run `uv run --locked uvicorn slotguard.main:create_app --factory --reload --port 8010`.
Stop a competing Compose API first. Stop the stack with `docker compose down`;
this preserves the PostgreSQL volume.

## Reproduce the core demonstration

Use a dedicated local database with the default settings. Keep the optional
expiry poller and other load tests idle.

```powershell
uv run --locked python scripts/check_auth.py
uv run --locked python scripts/check_inventory.py
uv run --locked python scripts/race_holds.py --seats 1
uv run --locked python scripts/race_holds.py --seats 10
uv run --locked python scripts/race_resolution.py
uv run --locked python scripts/check_availability.py
uv run --locked python scripts/check_hold_limit.py
uv run --locked pytest -vs tests/integration/test_expiration_worker.py::test_worker_process_restart_before_commit
```

The checks create and remove synthetic fixtures. A hard process stop can
leave data. For deliberate Redis outages, worker use and debugging, see
[the operations guide](docs/operations.md).

For a single version-aware acceptance run, use
`uv run --locked python scripts/release_demo.py`. See the
[release guide](docs/release.md) for the outage rehearsal and release gate.

## API surface

Default prefix is `/api/v1`. Protected routes use
`Authorization: Bearer <token>`. To explore manually, provision a local
administrator with `uv run --locked python scripts/create_local_admin.py`
and follow the registration, login and inventory examples in the linked
guides.

| Method | Route after /api/v1 | Access |
| --- | --- | --- |
| POST | /auth/register, /auth/login | Public |
| GET | /auth/me | Signed in |
| POST | /auth/logout | Signed in |
| GET | /admin/inventory/summary | Admin |
| POST | /admin/events | Admin |
| GET | /events, /events/{event_id} | Public |
| POST | /admin/events/{event_id}/seats | Admin |
| PATCH | /admin/events/{event_id}/seats/{seat_id} | Admin |
| GET | /events/{event_id}/seats, /events/{event_id}/availability | Public |
| POST | /reservations | Signed in |
| GET | /reservations/{reservation_id} | Owner |
| POST | /reservations/{reservation_id}/confirm | Owner |
| POST | /reservations/{reservation_id}/cancel | Owner |

Operational routes `/health/live`, `/health/ready` and `/metrics` are
outside the versioned prefix. The two health routes are documented in Swagger.
Expected application errors use a JSON code and message. A successful hold
can be replayed with the same `Idempotency-Key` and request body within the
retention window. Check current state with GET after an uncertain response.

## Engineering and testing

Python 3.12, FastAPI, Pydantic Settings, SQLAlchemy 2 async, asyncpg, Alembic,
PostgreSQL 17, Redis 7, Argon2id, Prometheus client, uv, Docker Compose,
pytest, Ruff, mypy, Locust and GitHub Actions.

```powershell
uv run --locked pre-commit run --all-files
uv run --locked pytest --cov=slotguard --cov-report=term-missing
uv run --locked pytest -m concurrency -v
uv run --locked --group benchmark python scripts/benchmark.py --profile standard --repeat 3
uv run --locked python scripts/profile_postgres.py
```

Tests requiring real services run on PostgreSQL and Redis. Offline tests
use `uv run --locked pytest -m "not services"`. The CI coverage floor is 85%.
A Day 11 local Linux run passed 199 tests at 98.16% coverage. Use the current
CI result for the latest code. Reports are stored in ignored local output
directories.

## Design documentation

| Guide | Topic |
| --- | --- |
| [Release](docs/release.md) / [changelog](CHANGELOG.md) | Acceptance checklist and release history |
| [Architecture](docs/architecture.md) | ER diagram, lifecycle and concurrency sequence |
| [Decisions](docs/decisions.md) | ADRs and alternatives |
| [Schema](docs/schema.md) | Constraints, indexes, migration revisions |
| [Authentication](docs/authentication.md) | Tokens, hashing and roles |
| [Event inventory](docs/events.md) | Cursor pagination, atomic batches and version checks |
| [Hold API](docs/holds.md) | Seat locks, deadlines and idempotency |
| [Resolution](docs/resolution.md) | Retry-safe confirmation and cancellation |
| [Expiry worker](docs/expiry-worker.md) | Batches, skip-locked, crash recovery |
| [Availability](docs/availability.md) / [rate limiting](docs/hold-rate-limit.md) | Redis behavior and fallback |
| [Observability](docs/observability.md) / [operations](docs/operations.md) | Health, metrics and failure recovery |
| [Load testing](docs/load-testing.md) / [performance](docs/postgres-performance.md) | Verified benchmarks and query analysis |

## Scope and next steps

The application supports assigned concert seats, one seat per hold. Confirmed
bookings are terminal. Payments, refunds, multi-seat atomic orders, public
deployment, account recovery and distributed metric aggregation are outside
the current scope. The [architecture guide](docs/architecture.md#deployment-limits)
describes remaining security, availability and scaling work.

See [CONTRIBUTING.md](CONTRIBUTING.md) for development standards. Distributed
under the [MIT License](LICENSE).
