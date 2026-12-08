"""Invitations and password reset by one-time link (docs/43; docs/39 D5).

An admin creates a link; its token is returned once and only its SHA-256 is
stored. Opening the link shows whose it is; completing it sets the password,
marks the link used and voids the user's other open links, all in one
transaction, and stamps `password_changed_at` so older sessions end.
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
MAX_PASSWORD_BYTES = 72  # bcrypt reads no further; longer is refused, not truncated


class LinkInvalid(ValueError):
    """Unknown, used or expired: one answer for all three."""


class UserNotInTenant(LookupError):
    pass


class WeakPassword(ValueError):
    pass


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
    if password.strip().lower() == username.lower():
        raise WeakPassword("The password cannot be the username.")


def _issue(conn, username: str, tenant_id: str, purpose: Purpose, created_by: str) -> IssuedLink:  # type: ignore[no-untyped-def]
    """Void the user's open links and create a new one, in the caller's transaction."""
    conn.execute(
        "UPDATE one_time_links SET used_at = now() WHERE username = %s AND used_at IS NULL",
        (username,),
    )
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


def reset_link(username: str, tenant_id: str, created_by: str) -> IssuedLink:
    """A reset link for a member of `tenant_id`; anyone else is `UserNotInTenant`."""
    with connect() as conn, conn.transaction():
        member = conn.execute(
            "SELECT 1 FROM tenant_users WHERE username = %s AND tenant_id = %s",
            (username, tenant_id),
        ).fetchone()
        if member is None:
            raise UserNotInTenant(username)
        return _issue(conn, username, tenant_id, "reset", created_by)


def describe(token: str) -> LinkInfo:
    with connect() as conn:
        row = conn.execute(
            "SELECT l.username, u.display_name, l.purpose, l.expires_at FROM one_time_links l "
            "JOIN users u ON u.username = l.username "
            "WHERE l.token_hash = %s AND l.used_at IS NULL AND l.expires_at > now()",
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
    """Set the password through a valid link. Exactly one caller wins a race."""
    info = describe(token)
    check_password(info.username, password)
    new_hash = hash_password(password)
    with connect() as conn, conn.transaction():
        claimed = conn.execute(
            "UPDATE one_time_links SET used_at = now() "
            "WHERE token_hash = %s AND used_at IS NULL AND expires_at > now() "
            "RETURNING username",
            (token_hash(token),),
        ).fetchone()
        if claimed is None:
            raise LinkInvalid()
        conn.execute(
            "UPDATE one_time_links SET used_at = now() WHERE username = %s AND used_at IS NULL",
            (claimed["username"],),
        )
        conn.execute(
            "UPDATE users SET password_hash = %s, password_changed_at = now() WHERE username = %s",
            (new_hash, claimed["username"]),
        )
    return info
