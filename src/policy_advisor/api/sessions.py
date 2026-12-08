"""Signed session cookie. The cookie carries the username, the tenant claim
and when it was issued, signed with AUTH_COOKIE_KEY and time-limited to
seven days like the prototype. A password change ends older sessions (docs/43). HttpOnly + SameSite=Lax: JavaScript cannot read
it and cross-site POSTs do not carry it."""

import time
from datetime import UTC, datetime

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.responses import Response

from policy_advisor.config import get_settings

SESSION_COOKIE = "pa_session"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 3600
_SALT = "policy-advisor-web-session"


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().auth_cookie_key.get_secret_value(), salt=_SALT)


def create_session_token(username: str, tenant_id: str | None = None) -> str:
    # "i": when the session was issued, in milliseconds, so a password change
    # in the same second still ends it (docs/43).
    payload: dict[str, str | int] = {"u": username, "i": int(time.time() * 1000)}
    if tenant_id:
        payload["t"] = tenant_id
    return _serializer().dumps(payload)


def read_session(token: str) -> tuple[str, str | None] | None:
    """(username, tenant claim) from a valid cookie, else None. The tenant is
    a claim the request dependency checks against `tenant_users`; the
    middleware uses it to set the tenant before any query runs."""
    try:
        payload = _serializer().loads(token, max_age=SESSION_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict):
        return None
    username = payload.get("u")
    if not isinstance(username, str) or not username:
        return None
    tenant = payload.get("t")
    return username, (tenant if isinstance(tenant, str) and tenant else None)


def session_issued_at(token: str) -> datetime | None:
    """When a valid cookie was issued (UTC), else None. Cookies from before
    the "i" claim fall back to the signature's own time, in whole seconds."""
    try:
        payload, signed = _serializer().loads(
            token, max_age=SESSION_MAX_AGE_SECONDS, return_timestamp=True
        )
    except (BadSignature, SignatureExpired):
        return None
    issued = payload.get("i") if isinstance(payload, dict) else None
    if isinstance(issued, int):
        return datetime.fromtimestamp(issued / 1000, UTC)
    return signed


def outlived_password(token: str, password_changed_at: datetime | None) -> bool:
    """True when the password changed after this session was issued (docs/43)."""
    if password_changed_at is None:
        return False
    issued = session_issued_at(token)
    return issued is None or issued < password_changed_at


def read_session_token(token: str) -> str | None:
    session = read_session(token)
    return session[0] if session else None


def set_session_cookie(response: Response, username: str, tenant_id: str | None = None) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(username, tenant_id),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=get_settings().session_cookie_secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
