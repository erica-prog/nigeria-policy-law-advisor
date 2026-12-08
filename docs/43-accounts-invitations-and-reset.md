# 43 — Accounts: invitations and password reset by one-time link

**Status:** implemented (docs/41 slice F4, docs/39 P4-D, decision D5 accepted 2026-10-28).
The API only; the screens that open a link belong to the front-end phase (docs/41 N1).

## What a firm can do now

Until now an account could only be made by someone with a shell on the server
(`scripts/add_user.py`), and a forgotten password had no way back. D5 chose the smallest
lifecycle a firm can run itself, with no public sign-up and no email sender:

1. **An admin invites a colleague.** `POST /api/tenant/invitations` creates the account in
   the admin's firm, with a role and no password, and returns a link once.
2. **An admin issues a reset link** for a member of their own firm:
   `POST /api/tenant/users/{username}/reset-link`.
3. **The admin hands the link over themselves**, by whatever channel the firm trusts. The
   system sends nothing.
4. **The colleague opens the link and sets a password.** The client calls
   `POST /api/auth/one-time-link` to show whose link it is, then
   `POST /api/auth/one-time-link/complete` with the new password. They then log in as usual.

## The threat model and what answers each threat

| Threat | Answer |
|---|---|
| A link is guessed | 32 random bytes (`secrets.token_urlsafe`), about 256 bits. Nothing to rate-limit. |
| A database copy leaks live links | Only the SHA-256 of a token is stored; the token itself is shown once, in the admin's response. A fast hash is enough for a 256-bit random value; bcrypt is for passwords people choose. |
| A link is used twice, or by two tabs at once | Completion is one conditional `UPDATE ... WHERE used_at IS NULL AND expires_at > now() RETURNING`, in the same transaction as the password change. Only one caller gets the row. |
| An old link is found later | Every link expires after `ONE_TIME_LINK_HOURS` (24). Issuing a new link for a user, or completing one, voids that user's other unused links. |
| The link leaks through logs or the Referer header | The client puts the token in the URL fragment (`/#/set-password/<token>`), which browsers never send to a server; the API takes it only in a POST body. No log line carries a token. |
| An admin resets a user in another firm | The target must be a member of the admin's own firm; otherwise the answer is 404, the same as for a user who does not exist, so firms cannot probe each other's usernames. |
| Someone who still has the old password, or an old session, keeps access | A completed link sets `users.password_changed_at`. A session cookie signed before that moment is refused on its next request, on every route. |
| A weak password | 12 to 72 bytes (bcrypt reads only the first 72, so longer is refused, not silently truncated), and not the username. |
| An invitation overwrites an account | Inviting an existing username is refused (409); reset is the only way to change a password. |

What this does not cover, deliberately: no self-service "forgot password" (it needs a
verified email channel the product does not have), no multi-factor authentication, no
lockout after failed logins. Each is a later decision; the first two belong with an
identity provider if a firm asks for single sign-on.

## The data

Migration `0015_one_time_links.sql`:

- `one_time_links (token_hash, username, tenant_id, purpose, created_by, created_at,
  expires_at, used_at)`, `purpose` is `invite` or `reset`.
- `users.password_hash` may now be null: an invited user who has not set a password cannot
  log in (the login check already treats a missing hash as a failure, at the same cost).
- `users.password_changed_at`.

`one_time_links` is a global table like `users`: the person opening a link is not logged
in, so there is no tenant to scope the lookup by. Row-level security is on with the same
allow-all policy for the application role as `users`; the firm is still recorded on each
link, and the admin routes act only within the admin's own firm.

## Observability

Events, never with a token or a password: `invitation_created`, `reset_link_created`
(each with the admin and the user), `one_time_link_completed` (user and purpose),
`one_time_link_refused` (no username, because an invalid token names nobody).

## Verification

`tests/api/test_one_time_links.py`: invitation and reset end to end through the API;
reuse, expiry and a second concurrent completion refused; a new link voids the old; the
stored value is a hash; an admin cannot reach another firm's user; a reviewer or lawyer
cannot invite; an old session is refused after a reset; password bounds. Each guard's
test was shown to fail with the guard removed.
