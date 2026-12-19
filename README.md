# SlotGuard

A high-concurrency reservation engine for managing limited inventory
under competing requests.

SlotGuard explores transactional consistency, database locking,
idempotent operations and failure recovery through a concert seat
reservation system.

## Project status

Under active development.

The current implementation establishes the FastAPI application
foundation, typed configuration, structured logging and automated
testing.

## Engineering objectives

- Prevent double booking under concurrent demand.
- Enforce reservation correctness through PostgreSQL.
- Support temporary holds and automatic expiration.
- Handle duplicate requests safely.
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

Planned infrastructure includes PostgreSQL, SQLAlchemy, Alembic,
Redis and Docker Compose.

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

### Configure the environment

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Linux and macOS:

```bash
cp .env.example .env
```

### Start the development server

```bash
uv run uvicorn slotguard.main:create_app --factory --reload
```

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

## Running tests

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

## Development roadmap

- [x] Application foundation
- [x] Typed configuration
- [x] Structured logging
- [x] Liveness endpoint
- [x] Initial automated tests
- [ ] Continuous integration and code quality
- [ ] PostgreSQL persistence
- [ ] Authentication and authorization
- [ ] Event and inventory management
- [ ] Transactional reservation engine
- [ ] Reservation expiration and recovery
- [ ] Idempotent request processing
- [ ] Redis caching and rate limiting
- [ ] Concurrent correctness verification
- [ ] Performance benchmarks

## License

Distributed under the [MIT License](LICENSE).