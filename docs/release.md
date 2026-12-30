# Release and demonstration

## Local release gate

Use an isolated development checkout. Keep your local `.env` private. Follow
the [README](../README.md) for first-time configuration. The runner checks
loopback settings and the default API prefix, and the API must be rebuilt from
the same version as the installed Python package. Do not point this demo at
a shared environment. Leave the optional expiry worker stopped while the
strict demo runs.

```powershell
uv sync --locked --dev
docker compose up -d --build --wait postgres redis api
uv run --locked alembic upgrade head
uv run --locked alembic check
uv run --locked pre-commit run --all-files
uv run --locked pytest --cov=slotguard --cov-report=term-missing -q
uv run --locked python scripts/release_demo.py
uv run --locked --group benchmark python scripts/benchmark.py --profile smoke
uv run --locked python scripts/profile_postgres.py --users 4
```

Run each command only after the preceding command has succeeded. The
runner returns nonzero on the first failed check. Each child script has its
own 120-second process timeout. A hard stop may leave synthetic data; inspect
the logged run identifiers and use the operations guide. Do not reset an
existing database to make a failed run disappear.

A successful normal demo checks:

- Ready PostgreSQL and Redis, and matching installed and OpenAPI versions.
- Registration, login, role checks, logout and inventory management.
- Availability, cache behavior, per-account hold limits and replay.
- Exactly one winner and 99 conflicts for 100 users competing for one seat.
- Exactly 10 winners and 90 conflicts for 100 users competing for 10 seats.
- Confirmation/cancellation races and duplicate terminal requests.
- Positive success/conflict counter and histogram samples on the reservation route.
- Final readiness.

The independent race scripts inspect committed PostgreSQL state and remove
their fixtures. Positive metrics samples are cumulative since process start.
FastAPI can expose the router-local template (`/reservations`) rather than
the full prefixed path; both registered forms are accepted. The samples
are not measurements of the current run alone. The runner saves its
step results to `benchmarks/output/demo-<uuid>.json`. CI uploads the report
for inspection. The report does not replace the benchmark or test results.

## Degraded Redis test

After a passing normal run, on the dedicated local Docker stack:

```powershell
docker compose stop redis
if ($LASTEXITCODE -ne 0) { throw "Could not stop Redis" }
try {
    uv run --locked python scripts/release_demo.py --expect-degraded
    if ($LASTEXITCODE -ne 0) { throw "Degraded demo failed" }
}
finally {
    docker compose up -d --wait redis
    if ($LASTEXITCODE -ne 0) { throw "Redis restoration failed" }
}
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

The degraded run verifies database-backed availability, admission fallback,
the one-seat race and resolution. The service must return to ready after
Redis restoration. The runner never stops services itself.

## Five-minute live demonstration

1. Open Swagger at `http://127.0.0.1:8010/docs` and show the current version.
2. Explain the architecture diagram: the seat row lock serializes competing
   writes, and the partial unique index protects the final invariant.
3. Run `uv run --locked python scripts/race_holds.py --seats 1`. Explain
   why 99 conflicts are expected and why checking the database matters.
4. Run `uv run --locked python scripts/race_resolution.py`. Explain
   terminal states, deadline checks and retries.
5. Open `http://127.0.0.1:8010/metrics`, then show the saved benchmark
   comparison. Explain that local measurements depend on hardware and load.

If time allows, use the Redis failure rehearsal and the focused worker
restart test from the [operations guide](operations.md). Keep the saved
normal and degraded demo reports for interview preparation.

## Release publishing checklist

- Both final PRs are reviewed, checked and merged; the main working tree is clean.
- Run the local release gate and degraded rehearsal against the merged checkout.
- Check `git log -1`, the exact main CI run, and Alembic head.
- Confirm `uv run --locked python -c "from importlib.metadata import version; print(version('slotguard'))"`
  and OpenAPI report version 1.0.0.
- Confirm no existing `v1.0.0` tag or GitHub release. Never overwrite a release tag.
- Publish a source release from the exact verified main commit with the
  [changelog](../CHANGELOG.md). No package-registry publication is required.
- Check the published tag, release page and main CI badge.

This is a portfolio release, with a reproducible local setup and documented
limitations. HTTPS termination, production secret management, backups,
disaster recovery, capacity planning and external integrations remain future work.
