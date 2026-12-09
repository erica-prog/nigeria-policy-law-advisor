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
   `POST /api/tenant/users/{username}/reset-link`. Issuing it ends the member's sessions
   and their old password at once; they get back in only through the link.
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
| An old link is found later | Every link expires after `ONE_TIME_LINK_HOURS` (24; refused outside 1 to 168). Issuing a new link for a user, or completing one, voids that user's other unused links. Every write that touches a user's links first locks the user's row, so two admins issuing at once still leave one open link, and a unique index on open links per user is the backstop. |
| The link leaks through logs or the Referer header | The client puts the token in the URL fragment (`/#/set-password/<token>`), which browsers never send to a server; the API takes it only in a POST body. No log line carries a token. |
| An admin resets a user in another firm | The target's own firm (their first membership, the one login uses) must be the admin's firm; a second membership in the admin's firm does not count. Otherwise the answer is 404, the same as for a user who does not exist. |
| A user changes firm while a link is outstanding | A link counts only while the firm that issued it is still the user's own firm; it is checked again inside the completing transaction, so the old firm's admin cannot use it. |
| Login tells existing accounts apart | A password over 72 bytes, or a NUL in the username, is refused before the lookup at the cost of one bcrypt check, so the status and the time are the same for every name. |
| Someone who still has the old password, or an old session, keeps access | Issuing a reset link clears the password and sets `users.password_changed_at` at once, so a lost laptop or a departing colleague is cut off before anyone uses the link; completing a link sets it again. A session cookie signed before that moment is refused on its next request, on every route. Both times come from the application's clock, so a database clock that drifts cannot let a session survive or refuse a fresh one. |
| A weak password | 12 to 72 bytes (bcrypt reads only the first 72, so longer is refused, not silently truncated), at least 5 different characters, and not the username. There is no common-password list yet. |
| An invitation overwrites an account | Inviting an existing username is refused (409); reset is the only way to change a password. |

Usernames are global, so an admin inviting a name already taken anywhere gets `409
user_exists`: invitation does reveal that a username exists somewhere. The reset route
reveals nothing about other firms.

What this does not cover, deliberately: no self-service "forgot password" (it needs a
verified email channel the product does not have), no multi-factor authentication, no
lockout after failed logins. Each is a later decision; the first two belong with an
identity provider if a firm asks for single sign-on.

## Found in review (2026-12-08)

`qa-security-reviewer` reviewed the first version of this slice and reproduced each
finding with a probe. What changed:

| Finding | Was | Now |
|---|---|---|
| High: takeover through a second membership | `manage_tenants add-user` adds a row and leaves the first; the reset route accepted any membership, so another firm's admin could reset the account and log in to the first firm | The user's own firm must be the admin's, at issue and at use; the script's help no longer says it moves accounts |
| Medium: link outlives a firm change | Completion never re-checked the firm | Checked again inside the completing transaction |
| Medium: login enumeration over 72 bytes | bcrypt 5 raises above 72 bytes: 500 for unknown and invited names, a fast 401 for accounts with a password | Refused before the lookup, at one check's cost, 401 for everyone |
| Low: concurrent issues | Two issues at once left two open links (and two completions could deadlock) | User row lock; unique index on open links (migration `0016`) |
| Low: thin record | `used_at` alone could not say which link set the password | `outcome` is `completed` or `voided` |
| Low: weak passwords | Twelve spaces were accepted | At least 5 different characters |
| Low: two clocks | Session time from the app, cut-off from the database | Both from the app |
| Informational | NUL bytes gave a 500; `ONE_TIME_LINK_HOURS` unbounded | 422; bounded to 1 to 168 |

## Open decisions

Two findings are design questions, not defects, and wait on the developer:

1. **An admin can take over any account in their own firm, including another admin's.**
   D5 has the admin hold the token, so an admin can reset a colleague, complete the link
   themselves and read that colleague's private matters (and use their stored Claude key).
   The only sign today is that the colleague's password stops working, plus the
   `reset_link_created` and `one_time_link_completed` log events. Options: forbid admins
   resetting admins (the operator does it with a script); show the user "your password
   was reset through a link issued by ada on ..." at next login; write issue and
   completion to a database audit table like the review events.
2. **An admin cannot cut off an account at once.** *Decided 2026-12-08: issuing a reset
   link ends the user's sessions and clears their password in the same transaction.* An
   unused link therefore leaves the account locked until a new link is used, which is the
   point. Test: `test_issuing_a_reset_cuts_off_access_at_once`.

Also still open, smaller: no admin view of outstanding links and no way to revoke one
except issuing another; link rows are never purged, and the firm reference has no
delete action, so it will block deleting a firm (a retention job item, docs/37); no
login throttling (above); the set-password screen must clear the token from the address
bar with `history.replaceState` and load nothing from third parties (front-end phase).

## The data

Migration `0015_one_time_links.sql`:

- `one_time_links (token_hash, username, tenant_id, purpose, created_by, created_at,
  expires_at, used_at)`, `purpose` is `invite` or `reset`.
- `users.password_hash` may now be null: an invited user who has not set a password cannot
  log in (the login check already treats a missing hash as a failure, at the same cost).
- `users.password_changed_at`.

Migration `0016_one_time_link_guards.sql`: `outcome` (`completed` or `voided`; NULL for
links closed before it), and a unique index allowing one open link per user.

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
stored value is a hash; an admin cannot reach another firm's user, even one with a
second membership in the admin's firm; a link dies when its user changes firm; a
reviewer or lawyer cannot invite; an old session is refused after a reset; an overlong
login password answers the same for every name; concurrent issues leave one open link;
each closed link records its outcome; password bounds and variety; NUL bytes; the
application clock; the link-lifetime bounds. Each guard's test was shown to fail with
the guard removed.
