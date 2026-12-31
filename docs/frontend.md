# Browser interface

Open http://127.0.0.1:8010/ (or the configured API port) after bringing up
the existing Compose services and applying migrations. FastAPI serves the
browser assets at `/app/` alongside the existing APIs and Swagger UI.
The application reads its API prefix from `/app/config.json`.

The first frontend increment supports sign-in, registration, sign-out,
upcoming concert browsing, search over loaded pages, cursor pagination,
concert detail and the public availability snapshot. Event data comes
only from PostgreSQL-backed APIs; the original arena illustration is
decorative. No real-world performer or event is implied by the image.

Create a local administrator using `uv run --locked python scripts/create_local_admin.py`
and use the admin routes in `/docs` to create an upcoming concert and
seats if the catalogue is empty. Sign in on the browser interface with
the same credentials. The browser stores bearer credentials in memory
only; refreshing the page requires signing in again. Sign-out attempts
server revocation, with an explicit local-only fallback if the network
fails.

## Design and architecture

- Same-origin ES modules and CSS; no npm runtime packages or separate web
  server. The same Docker image includes the browser assets.
- Responsive layouts with keyboard-focus indication, named controls,
  native sign-in dialog, reduced-motion support and real loading/error/empty
  states. No user or API text is interpreted as markup.
- The public summary is a time-stamped snapshot, not a seat guarantee.
  PostgreSQL remains authoritative for reservation commands.
- The existing API routes and migrations are unchanged.

## Local verification

Node.js 22 or later is needed only for browser-module unit tests, not
for serving the interface.

```powershell
node --test tests/web/*.test.mjs
uv run --locked pytest tests/integration/test_browser_frontend.py -q
docker compose up -d --build --wait api
Start-Process "http://127.0.0.1:8010/"
```

Verify registration, login, logout, concert pagination/search, the
availability detail view, and the empty/error states using the real API.
Never share screenshot credentials or session tokens. For public hosting,
protect the service with HTTPS and appropriate network/access controls.
