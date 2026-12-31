# Browser interface

Open http://127.0.0.1:8010/ (or the configured API port) after bringing up
the existing Compose services and applying migrations. FastAPI serves the
browser assets at `/app/` alongside the existing APIs and Swagger UI.
The application reads its API prefix from `/app/config.json`.

The browser supports sign-in, registration, sign-out,
upcoming concert browsing, search over loaded pages, cursor pagination,
concert detail, the public availability snapshot, interactive assigned-seat
selection and transactional reservation commands. Event data comes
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

## Booking lifecycle

1. Open a concert and select an enabled, available seat. The grid uses
   venue-defined labels; it is not a physical floor plan. The summary
   may be cached and the seat listing can change while you browse.
2. Sign in and click **Hold seat**. A fresh UUID idempotency key is used
   for this attempt. A network failure, a 429 or a server error retains
   the same key so a retry cannot accidentally create a second hold.
   A replay is followed by an owner-only reservation read.
3. The countdown displays the server's `expires_at` using the browser
   clock. It is advisory; only PostgreSQL and the API decide whether a
   confirmation is valid. At zero, check status or cancel to reconcile.
4. Confirm or cancel, then verify the returned status and seat listing.
   A failed resolution triggers an owner-only read because a conflict
   may commit expiration. Once a reservation is terminal you can choose
   another seat. A pending or held reservation can be reopened via
   **My reservation** while navigating within the page.
5. Sign-out clears locally held session state; it does not cancel a
   server-side hold. Refreshing the page also clears the in-memory
   reservation reference. The backend still releases expired holds
   logically, and the optional worker persists expiration.

The app deliberately does not implement checkout/payment, ticket delivery,
reservation history, or administrator inventory management yet.
A user may still use the API directly; UI restrictions are not guarantees
of authorization, uniqueness or quota. The backend enforces those rules.

### Manual browser acceptance

- Two different users (separate browser profiles) select the same available
  seat. One hold must succeed; the loser receives a conflict and can refresh.
- Retry an interrupted hold using the pending request button; do not start a
  new attempt while the original outcome is uncertain.
- Confirm a held seat, verify its state becomes booked, and check the same
  reservation reference. On a second seat, cancel a hold and verify it is
  available again.
- Exercise the application on a narrow mobile viewport and using only
  the keyboard. Verify sign-out clears the previous account's reservation.
- Use the existing backend race scripts to verify PostgreSQL independently
  under high contention; a visual click test does not replace them.
