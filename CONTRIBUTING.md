# Contributing to SlotGuard

SlotGuard is a Python backend project focused on transactional
correctness, concurrent inventory allocation and reliable
reservation processing.

Contributions should preserve data consistency, maintainability
and reproducible behavior.

## Development prerequisites

- Python 3.12
- uv
- Git

## Local setup

Clone your fork or the main repository.

```bash
git clone https://github.com/manjunath-novus/slotguard.git
cd slotguard
```

Install the locked dependencies.

```bash
uv sync --locked --dev
```

Install local Git hooks.

```bash
uv run pre-commit install
```

Start Docker Desktop and initialize the development dependencies.

```bash
uv run --locked python scripts/init_env.py
docker compose up --wait postgres redis
uv run --locked alembic upgrade head
```

Start the development server.

```bash
uv run uvicorn slotguard.main:create_app --factory --reload
```

## Development workflow

1. Open or select a relevant issue.
2. Synchronize your main branch.
3. Create a focused working branch.
4. Implement the change.
5. Add or update relevant tests.
6. Run all quality checks.
7. Submit a pull request.

External contributors can work through a fork.

## Branch naming

| Prefix | Purpose |
|---|---|
| `feat/` | New functionality |
| `fix/` | Defect correction |
| `test/` | Test improvements |
| `perf/` | Performance optimization |
| `refactor/` | Internal restructuring |
| `docs/` | Documentation |
| `ci/` | Continuous integration |
| `chore/` | Maintenance |

## Commit conventions

Use Conventional Commits.

```text
feat: implement temporary reservation holds
fix: reject expired reservation confirmations
test: verify concurrent reservation behavior
perf: optimize inventory availability queries
docs: document transaction boundaries
```

Keep commits focused on meaningful changes.

## Code quality

Run the following checks before submitting a pull request.

```bash
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src
uv run --locked pytest --cov=slotguard --cov-report=term-missing
```

Run all configured pre-commit hooks.

```bash
uv run pre-commit run --all-files
```

## Testing standards

- Add regression tests for bug fixes.
- Cover successful and unsuccessful operations.
- Keep tests isolated and reproducible.
- Use real PostgreSQL transactions for database concurrency tests.
- Verify database state independently of HTTP responses.
- Maintain the configured minimum coverage of 85%.

## Reservation engineering principles

Changes affecting reservation correctness must preserve these
design requirements:

- PostgreSQL remains the authoritative inventory store.
- A seat cannot have multiple active reservations.
- Reservation transitions must follow the defined lifecycle.
- Database transactions must have explicit boundaries.
- Duplicate requests must be handled safely.
- Redis failures must preserve booking correctness.
- Transaction failures must leave no partially committed state.

## Pull request guidelines

Each pull request should explain:

- The problem being addressed
- The proposed solution
- Relevant implementation decisions
- Test results
- Database migration requirements
- Known limitations and trade-offs

Link the relevant GitHub issue when available.

## Performance claims

Performance improvements should include reproducible measurements,
workload details and environment information.

Clearly distinguish measured results from expected outcomes.

## Configuration and sensitive data

- Never commit `.env` files.
- Keep `.env.example` free of real credentials.
- Avoid logging passwords, tokens and sensitive user information.
- Use synthetic data for development and demonstrations.
