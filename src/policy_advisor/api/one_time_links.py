"""Invitations and password reset by one-time link (docs/43; docs/39 D5).

An admin creates a link; its token is returned once and only its SHA-256 is
stored. Opening the link shows whose it is; completing it sets the password,
marks the link used and voids the user's other open links, all in one
transaction, and stamps `password_changed_at` so older sessions end.

A link is bound to the firm whose admin issued it, and that firm must be the
user's own firm (their first membership, the one login uses) both when the
link is issued and when it is used. Every write that touches a user's links
first locks the user's row, so issuing and completing never interleave.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from policy_advisor.api.credentials import UserExists, hash_password
from policy_advisor.config import get_settings
from policy_advisor.db import connect
from policy_advisor.tenancy import ROLES, Role

Purpose = Literal["invite", "reset"]
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
MIN_PASSWORD_CHARS = 12
MIN_DISTINCT_CHARS = 5
MAX_PASSWORD_BYTES = 72  # bcrypt reads no further; longer is refused, not truncated

# The firm a user logs in to: their first membership (tenancy.membership).
# A link counts only while its firm is that firm.
_LINK_FIRM_IS_HOME = (
    "one_time_links.tenant_id = (SELECT tu.tenant_id FROM tenant_users tu "
    "WHERE tu.username = one_time_links.username ORDER BY tu.created_at LIMIT 1)"
)


class LinkInvalid(ValueError):
    """Unknown, used or expired: one answer for all three."""


class UserNotInTenant(LookupError):
    pass


class WeakPassword(ValueError):
    pass


class AdminTarget(PermissionError):
    """An admin's password is reset by the operator, never by another admin."""


OPERATOR = "(operator)"  # created_by for links made on the server; no username has brackets
RECENT_RESET_DAYS = 90


@dataclass(frozen=True)
class IssuedLink:
    username: str
    purpose: Purpose
    token: str
    expires_at: datetime


@dataclass(frozen=True)
class LinkInfo:
    username: str
    display_name: str
    purpose: Purpose
    expires_at: datetime


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_password(username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD_CHARS:
        raise WeakPassword(f"Use at least {MIN_PASSWORD_CHARS} characters.")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise WeakPassword(f"Use at most {MAX_PASSWORD_BYTES} bytes (about 72 plain letters).")
    if len(set(password.strip())) < MIN_DISTINCT_CHARS:
        raise WeakPassword(f"Use at least {MIN_DISTINCT_CHARS} different characters.")
    if password.strip().lower() == username.lower():
        raise WeakPassword("The password cannot be the username.")


def _lock_user(conn, username: str) -> bool:  # type: ignore[no-untyped-def]
    """Hold the user's row until the transaction ends; False if there is none."""
    row = conn.execute("SELECT 1 FROM users WHERE username = %s FOR UPDATE", (username,)).fetchone()
    return row is not None


def _void_open(conn, username: str) -> None:  # type: ignore[no-untyped-def]
    conn.execute(
        "UPDATE one_time_links SET used_at = now(), outcome = 'voided' "
        "WHERE username = %s AND used_at IS NULL",
        (username,),
    )


def _issue(conn, username: str, tenant_id: str, purpose: Purpose, created_by: str) -> IssuedLink:  # type: ignore[no-untyped-def]
    """Void the user's open links and create a new one, in the caller's
    transaction, which must already hold the user's row (`_lock_user`)."""
    _void_open(conn, username)
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(hours=get_settings().one_time_link_hours)
    conn.execute(
        "INSERT INTO one_time_links (token_hash, username, tenant_id, purpose, created_by, "
        "expires_at) VALUES (%s, %s, %s, %s, %s, %s)",
        (token_hash(token), username, tenant_id, purpose, created_by, expires_at),
    )
    return IssuedLink(username=username, purpose=purpose, token=token, expires_at=expires_at)


def invite(
    username: str,
    display_name: str,
    role: Role,
    tenant_id: str,
    created_by: str,
    email: str = "",
) -> IssuedLink:
    """Create a passwordless account in `tenant_id` and its invitation link."""
    if not USERNAME.match(username):
        raise ValueError(
            "A username is 2 to 64 lowercase letters, digits, dots, dashes or underscores."
        )
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    with connect() as conn, conn.transaction():
        inserted = conn.execute(
            "INSERT INTO users (username, display_name, email, password_hash) "
            "VALUES (%s, %s, %s, NULL) ON CONFLICT (username) DO NOTHING",
            (username, display_name.strip() or username, email or None),
        ).rowcount
        if not inserted:
            raise UserExists(f"User '{username}' already exists.")
        conn.execute(
            "INSERT INTO tenant_users (tenant_id, username, role) VALUES (%s, %s, %s)",
            (tenant_id, username, role),
        )
        return _issue(conn, username, tenant_id, "invite", created_by)


def _cut_off(conn, username: str) -> None:  # type: ignore[no-untyped-def]
    """End the user's sessions and refuse the old password, now.

    A reset is asked for when a password is lost, a laptop is gone or someone
    is leaving, so access stops when the link is issued, not when it is used
    (docs/43, decision 2). The time is the application's, like the session's.
    """
    conn.execute(
        "UPDATE users SET password_hash = NULL, password_changed_at = %s WHERE username = %s",
        (datetime.now(UTC), username),
    )


def reset_link(
    username: str, tenant_id: str, created_by: str, *, allow_admin: bool = False
) -> IssuedLink:
    """A reset link for a user whose own firm is `tenant_id`. Issuing it ends
    the user's sessions and their old password at once (`_cut_off`).

    An admin is `AdminTarget` unless `allow_admin` (the operator's command,
    `scripts.manage_tenants reset-link`): whoever holds a reset link can take
    the account, and one admin must not be able to take another's, or their
    own, through the API (docs/43, decision 1).

    A second membership elsewhere does not count: login uses the first, so a
    link issued on the strength of a later one would hand another firm's
    admin an account that logs in to a different firm (docs/43). Anyone else
    is `UserNotInTenant`, the same answer as for a name that does not exist.
    """
    if not USERNAME.match(username):
        raise UserNotInTenant(username)
    with connect() as conn, conn.transaction():
        if not _lock_user(conn, username):
            raise UserNotInTenant(username)
        home = conn.execute(
            "SELECT tenant_id, role FROM tenant_users WHERE username = %s "
            "ORDER BY created_at LIMIT 1",
            (username,),
        ).fetchone()
        if home is None or home["tenant_id"] != tenant_id:
            raise UserNotInTenant(username)
        if home["role"] == "admin" and not allow_admin:
            raise AdminTarget(username)
        _cut_off(conn, username)
        return _issue(conn, username, tenant_id, "reset", created_by)


def describe(token: str) -> LinkInfo:
    with connect() as conn:
        row = conn.execute(
            "SELECT one_time_links.username, u.display_name, one_time_links.purpose, "
            "one_time_links.expires_at FROM one_time_links "
            "JOIN users u ON u.username = one_time_links.username "
            "WHERE one_time_links.token_hash = %s AND one_time_links.used_at IS NULL "
            f"AND one_time_links.expires_at > now() AND {_LINK_FIRM_IS_HOME}",
            (token_hash(token),),
        ).fetchone()
    if row is None:
        raise LinkInvalid()
    return LinkInfo(
        username=row["username"],
        display_name=row["display_name"] or row["username"],
        purpose=row["purpose"],
        expires_at=row["expires_at"],
    )


def complete(token: str, password: str) -> LinkInfo:
    """Set the password through a valid link. Exactly one caller wins a race.

    The claim re-checks, inside the transaction, everything `describe` saw:
    unused, unexpired, and still issued by the user's own firm, so a user
    moved to another firm after the link was issued is out of its reach.
    """
    info = describe(token)
    check_password(info.username, password)
    new_hash = hash_password(password)
    # The session cookie's issue time comes from this process's clock
    # (sessions.py), so the cut-off must too, not the database's.
    changed_at = datetime.now(UTC)
    with connect() as conn, conn.transaction():
        _lock_user(conn, info.username)
        claimed = conn.execute(
            "UPDATE one_time_links SET used_at = now(), outcome = 'completed' "
            "WHERE token_hash = %s AND username = %s AND used_at IS NULL "
            f"AND expires_at > now() AND {_LINK_FIRM_IS_HOME} RETURNING username",
            (token_hash(token), info.username),
        ).fetchone()
        if claimed is None:
            raise LinkInvalid()
        _void_open(conn, info.username)
        conn.execute(
            "UPDATE users SET password_hash = %s, password_changed_at = %s WHERE username = %s",
            (new_hash, changed_at, info.username),
        )
    return info


@dataclass(frozen=True)
class ResetNotice:
    issued_by: str
    completed_at: datetime


def recent_resets(username: str, limit: int = 5) -> list[ResetNotice]:
    """Resets of this user's password completed in the last 90 days, newest
    first, with who issued each link. Shown to the user after login, so an
    admin who resets an account and uses it cannot do so unseen (docs/43,
    decision 1). The link table is the record: issuer, firm, issue time, use
    time and outcome, written in the transactions that issue and use it."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT created_by, used_at FROM one_time_links "
            "WHERE username = %s AND purpose = 'reset' AND outcome = 'completed' "
            "AND used_at > now() - make_interval(days => %s) "
            "ORDER BY used_at DESC LIMIT %s",
            (username, RECENT_RESET_DAYS, limit),
        ).fetchall()
    return [ResetNotice(issued_by=r["created_by"], completed_at=r["used_at"]) for r in rows]
