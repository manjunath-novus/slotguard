# Accounts and access control

## Register a regular account

`POST /api/v1/auth/register` accepts JSON containing only `email` and
`password`. A successful response has status 201 and returns the UUID,
canonical email and USER role. Open /docs to try the request locally.
Never put credentials in the URL, logs, a commit or a screenshot.

- Strip surrounding email whitespace, validate syntax, encode international
  domains as ASCII and lowercase the entire address. This is an application
  policy. Mailbox ownership verification is separate work.
- Use 15 to 128 characters for a new password. Normalize Unicode to NFC
  and preserve spaces. Reject whitespace-only values and unexpected fields,
  including role. Validation errors return 422 without echoing request data.
- Hash with Argon2id before opening the write transaction. Each hash uses its
  own salt, 19 MiB, two iterations and one lane. A per-process limiter allows
  two simultaneous password jobs on worker threads. This bounds active hashing
  work. Request rate limiting and breached-password screening remain open.
- PostgreSQL assigns the role. INSERT ON CONFLICT targets only uq_users_email.
  In a race for the same address one transaction creates the user and the
  other receives 409. This provides feedback but discloses registration
  status. Revisit this trade-off before public deployment.

Run `uv run --locked alembic upgrade head` to apply 0003_access_sessions.
Tests create synthetic accounts locally and remove their specific rows.
Use a dedicated development database.

## Sign in and try a protected route

1. Open the local [Swagger UI](http://127.0.0.1:8010/docs). Register a test
   account and use the same JSON credentials at `POST /api/v1/auth/login`.
2. Copy access_token privately into Authorize. Enter only the token. HTTP
   clients send it as `Authorization: Bearer <token>`.
3. Call `GET /api/v1/auth/me`. It returns the ID, email and current role.
   A regular user gets 403 from `GET /api/v1/admin/inventory/summary`.
4. Call `POST /api/v1/auth/logout`. The current session is deleted and returns
   204. A subsequent /me or another logout with that token returns 401.
   Other sessions remain active.
5. To provision a separate local admin, use an interactive terminal and run
   `uv run --locked python scripts/create_local_admin.py`. Provide a fresh
   email and password at the prompts. Existing users cannot be promoted
   through this script. Log in with the new account to check admin access.

The summary counts configured seats and administratively enabled seats.
It does not subtract active holds. A 401 indicates missing or invalid
credentials. A 403 means an authenticated account lacks permission.
Errors contain code and message. An invalid login gives the same response
for a missing account and an incorrect password.

## Why use a database session?

The login service releases its initial database connection before checking
the password. It rechecks the credential snapshot under a shared row lock
before committing a session. A concurrent password change cannot create
a new session from the old snapshot. Each token contains 32 random bytes
encoded as URL-safe text. PostgreSQL stores only its SHA-256 digest. Passwords
use Argon2id because users choose them and they can be predictable.

A protected request looks up the live session and user role in PostgreSQL.
This costs a database query and avoids stale role claims. Role changes and
logout take effect on subsequent checks. In-flight requests may already
have passed authorization. Future inventory writes should check sensitive
conditions inside their write transaction. Redis is outside this decision.

The default absolute lifetime is 1,800 seconds. Set SLOTGUARD_SESSION_TTL_SECONDS
between 60 and 86,400 before starting the app. The database checks expiry at
request time. Physical removal of expired rows is deferred. Downgrading to
0002_reservations drops the session table and logs out all users.

## Local acceptance test

After starting Compose and migrating, run
`uv run --locked python scripts/check_auth.py`. Use `--port 8010` to specify
the API port. The script creates a unique synthetic user, changes only that
account to ADMIN and back, checks the same token, then logs out and deletes
the account. A hard stop can leave test data. The script expects the default
API prefix and a loopback development database. No token is printed.

This is a local project. Use HTTPS before any external deployment. Tokens
grant access to whoever holds them. Keep them out of URLs and logs. Rate
limiting, password recovery, expiry cleanup and email verification are pending.

## Design references

- [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [NIST password guidance](https://pages.nist.gov/800-63-4/sp800-63b.html)
- [OWASP session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
