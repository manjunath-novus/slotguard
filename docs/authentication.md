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

The branch uses the users table from 0001_inventory and leaves 0002_reservations
as the migration head. Tests create synthetic accounts locally and remove
their specific rows. Run them on a dedicated development database.

## Design references

- [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [NIST password guidance](https://pages.nist.gov/800-63-4/sp800-63b.html)
