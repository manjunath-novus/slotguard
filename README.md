# SlotGuard

[![SlotGuard CI](https://github.com/manjunath-novus/slotguard/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/manjunath-novus/slotguard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A high-concurrency reservation engine for managing limited inventory
under competing requests.

SlotGuard explores transactional consistency, database locking,
idempotent operations and failure recovery through a concert seat
reservation system.

## Project status

Under active development.

FastAPI now checks PostgreSQL and Redis readiness and provides
request-scoped database sessions. PostgreSQL enforces one active claim per
concert seat. Administrators manage events and seats. Visitors can browse
the public seat map. Customers can [hold a seat and inspect their own
reservation](docs/holds.md). Hold creation supports PostgreSQL-backed
idempotency keys for safe client retries. A new attempt can reclaim an overdue
hold.

## Race 100 customers for one seat

With the local API running and migrations applied, run
`uv run --locked python scripts/race_holds.py`. Expect one 201, 99 conflicts
and one unexpired hold. A separate PostgreSQL query checks the winning
account, reservation and seat. See [the race guide](docs/hold-race.md) for
ten seats, two workers, a Redis outage and measured local results.

## Measure availability and hold contention

Run `uv run --locked --group benchmark python scripts/benchmark.py --profile smoke`
against the local stack. The [Locust guide](docs/load-testing.md) explains
the larger profiles, latency percentiles, expected conflicts, and how the
runner checks every winning reservation against PostgreSQL.

## Inspect database performance

Run `uv run --locked python scripts/profile_postgres.py` on the migrated local
database. The [PostgreSQL profiling guide](docs/postgres-performance.md)
explains how to read the plans, count statements and separate connection
acquisition from the seat lock query.

## Race confirmation against cancellation

Run `uv run --locked python scripts/race_resolution.py` on the same local
stack. It verifies opposite commands, duplicate requests, the final owner
and timestamp in PostgreSQL, and whether the seat can be held again.
See [the resolution race guide](docs/resolution.md#reproduce-the-races).

## Release overdue holds

After `uv run --locked alembic upgrade head`, start automatic cleanup with
`docker compose --profile maintenance up -d --build expiry`. The worker
uses PostgreSQL and runs independently of API traffic. Stop it with
`docker compose --profile maintenance stop expiry` before running tests
that seed overdue holds.
See [the worker guide](docs/expiry-worker.md) for the crash recovery demo,
one-shot mode and retry record retention.

## Engineering objectives

- Prevent double booking under concurrent demand.
- Enforce reservation correctness through PostgreSQL.
- Support temporary holds and automatic expiration.
- Handle duplicate requests safely.
- Replay successful hold creation using an idempotency key.
- Recover expired holds through a restart-safe PostgreSQL worker.
- Preserve booking correctness during Redis outages.
- Provide reproducible concurrency and performance experiments.

## Technology stack

| Component | Technology |
|---|---|
| Language | Python 3.12 |
| API framework | FastAPI |
| Validation | Pydantic |
| Configuration | Pydantic Settings |
| Application server | Uvicorn |
| Dependency management | uv |
| Testing | Pytest, pytest-asyncio, HTTPX |

Docker Compose runs PostgreSQL 17, Redis 7 and the FastAPI service.

The API exposes low-cardinality Prometheus HTTP metrics at `/metrics` for
local operational inspection. See [Operational metrics](docs/observability.md)
for metric definitions and deployment limits.

## Getting started

### Prerequisites

- Python 3.12
- uv
- Git

### Clone the repository

```bash
git clone https://github.com/manjunath-novus/slotguard.git
cd slotguard
```

### Install dependencies

```bash
uv sync --locked
```

### Run the local stack

Start Docker Desktop with Linux containers. From the repository root run

```bash
uv run --locked python scripts/init_env.py
docker compose config --quiet
docker compose up --build --wait --wait-timeout 150
docker compose ps
docker compose exec -T api id -u
docker compose exec -T redis redis-cli ping
docker compose exec -T postgres psql -U slotguard -d slotguard -c "SELECT 1"
```

The setup script creates a private `.env` or appends only missing credentials.
Keep the generated credentials with the existing PostgreSQL volume. Changing
a password in the file alone cannot rotate credentials in an existing cluster.
The bootstrap PostgreSQL role is for local development only.

Expect three healthy containers, API UID 10001, PONG and a single row.
Open [Docker liveness](http://127.0.0.1:8010/health/live) or
[Docker Swagger UI](http://127.0.0.1:8010/docs).
All published ports bind to loopback. Override API port 8010, PostgreSQL
port 55432 or Redis port 56379 in `.env` if occupied. Within Compose,
use `postgres:5432` and `redis:6379`.

`docker compose down` preserves the PostgreSQL volume. Redis is ephemeral.
For startup issues check `docker compose logs --tail 50 api postgres redis`.
Avoid posting credentials or expanded Compose configuration in issue reports.

### Run the API directly for hot reload

```bash
docker compose up -d --wait postgres redis
uv run --locked uvicorn slotguard.main:create_app --factory --reload
```

The links below use the host development server on port 8000.

## API documentation

| Endpoint | Purpose |
|---|---|
| [Swagger UI](http://127.0.0.1:8000/docs) | Interactive API documentation |
| [ReDoc](http://127.0.0.1:8000/redoc) | API reference |
| [OpenAPI](http://127.0.0.1:8000/openapi.json) | API specification |
| [Liveness](http://127.0.0.1:8000/health/live) | Application health |

### Example request

```http
GET /health/live
```

### Example response

```json
{
  "status": "ok"
}
```

## Concerts

Administrators create future concerts. Anyone can browse upcoming shows or
look up one event. See [examples and cursor pagination](docs/events.md).

| Method | Path | Access |
|---|---|---|
| POST | /api/v1/admin/events | Admin |
| GET | /api/v1/events | Public |
| GET | /api/v1/events/{event_id} | Public |
| POST | /api/v1/admin/events/{event_id}/seats | Admin |
| PATCH | /api/v1/admin/events/{event_id}/seats/{seat_id} | Admin |
| GET | /api/v1/events/{event_id}/seats | Public |
| GET | /api/v1/events/{event_id}/availability | Public |
| POST | /api/v1/reservations | Signed in |
| GET | /api/v1/reservations/{reservation_id} | Owner |
| POST | /api/v1/reservations/{reservation_id}/confirm | Owner |
| POST | /api/v1/reservations/{reservation_id}/cancel | Owner |

See the [availability cache guide](docs/availability.md) for public counts,
invalidation and Redis outage tests. The detailed seat map and all seat
claims still read PostgreSQL. Run the local HTTP demo with
`uv run --locked python scripts/check_availability.py`.

The [hold rate limit](docs/hold-rate-limit.md) admits 30 attempts per
account per 60 seconds by default, including retries. Use
`uv run --locked python scripts/check_hold_limit.py` to demonstrate the 429
response and verify that a different account still reaches the seat check.

See [resolving a hold](docs/resolution.md) for the retry contract, lock order,
deadline policy and seat availability after cancellation.
Use the optional [Idempotency-Key header](docs/holds.md#idempotent-hold-retries)
to recover the original response when a hold request times out.

Read the [seat API guide](docs/events.md#seat-inventory). With the local
stack running and migrated, run `uv run --locked python scripts/check_inventory.py`
to create a synthetic show, submit competing edits and verify the stored
rows. The script removes its test data on exit.

## Accounts

Run migrations first. See [account rules, examples and limitations](docs/authentication.md).

| Route | Access | Success |
|---|---|---|
| POST /api/v1/auth/register | Public | 201, regular user |
| POST /api/v1/auth/login | Public | 200, bearer token |
| GET /api/v1/auth/me | Signed in | 200, current account |
| POST /api/v1/auth/logout | Signed in | 204, current session revoked |
| GET /api/v1/admin/inventory/summary | Admin | 200, total and enabled seats |

Run `uv run --locked python scripts/check_auth.py` against the local Compose
API after startup and migration. It uses and removes a synthetic account.

## Readiness and database setup

The API owns one SQLAlchemy async engine per process using asyncpg. Each request
gets a separate session. Services control transactions with `async with session.begin()`.
With the default pool size of 5 and overflow limit of 5, each API process can
borrow up to 10 connections. Allow extra capacity for workers and migrations.
The app disposes both client pools on shutdown.

| PostgreSQL | Redis | GET /health/ready | Status |
|---|---|---|---|
| Up | Up | 200 | ready |
| Up | Down | 200 | degraded |
| Down | Either | 503 | unavailable |

The probes run concurrently with a two-second default timeout.
Liveness remains independent. The API does not apply migrations on startup.
Run Alembic on the host with the Compose database running.

```bash
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked alembic check
```

Revision `0001_inventory` creates users, events and assigned seats.
Revision `0002_reservations` adds reservation history and a partial unique index.
Revision `0003_access_sessions` adds expiring access sessions.
Revision `0004_seat_version` versions edits and protects active reservations.
Revision `0005_idempotency_keys` stores successful hold responses for replay.
Read the [schema notes](docs/schema.md) before changing these tables.
Apply migrations before running integration tests, including on a fresh volume.

## Running tests

Start the services first with `docker compose up -d --wait postgres redis`.
Use a dedicated development environment. The rollback test uses a PostgreSQL
temporary table. Outage tests connect to closed ports without stopping containers.
To run the offline subset use `uv run pytest -m "not services"`.

Run the complete test suite:

```bash
uv run pytest -v
```

Run unit tests:

```bash
uv run pytest tests/unit -v
```

Run integration tests:

```bash
uv run pytest -m integration -v
```

### Two writers competing for a seat

Run against a migrated local development database. The fixture commits two
synthetic users and a seat, then removes its rows after the test. Use an
isolated test database. A hard stop can leave synthetic rows behind.

```bash
uv run --locked pytest tests/integration/test_seat_race.py -v
```

In the competing hold cases, the second insert waits on the first. PostgreSQL rejects it if the first
writer commits, and accepts it if the first rolls back. A separate session
checks the committed owner. Two other cases race a hold against disabling
the seat and verify the database constraint in both orders. These tests use
separate SQL connections and no HTTP traffic.
See [the transaction sequence](docs/schema.md#two-writers).

## Code quality

SlotGuard uses automated development checks to maintain
consistent and reproducible engineering standards.

| Tool | Responsibility |
|---|---|
| Ruff | Linting and formatting |
| mypy | Strict static type checking |
| pytest | Automated testing |
| pytest-cov | Statement and branch coverage |
| pre-commit | Local Git hooks |
| GitHub Actions | Continuous integration |

The configured minimum overall test coverage is 85%.

### Run quality checks

```bash
uv run pre-commit run --all-files
```

### Generate a coverage report

```bash
uv run pytest --cov=slotguard --cov-report=term-missing --cov-report=html
```

The generated HTML report is available at `htmlcov/index.html`.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup,
branch conventions, testing standards and pull request guidelines.

## Development roadmap

- [x] Application foundation
- [x] Typed configuration
- [x] Structured logging
- [x] Liveness endpoint
- [x] Initial automated tests
- [x] Continuous integration and code quality
- [x] PostgreSQL connection pool and Alembic environment
- [x] Persistent reservation records
- [x] Authentication and role-based access
- [x] Event creation and browsing
- [x] Seat inventory and availability
- [x] Transactional seat holds and owner lookup
- [x] Confirmation and cancellation of temporary holds
- [x] Reservation expiration and worker restart recovery
- [x] Idempotent hold creation with response replay
- [x] Redis availability summaries and invalidation
- [x] Per-account hold rate limiting with degraded mode
- [x] Concurrent hold verification over HTTP
- [x] [Controlled local load tests](docs/load-testing.md)

## License

Distributed under the [MIT License](LICENSE).
