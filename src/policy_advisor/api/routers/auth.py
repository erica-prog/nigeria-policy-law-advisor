from fastapi import APIRouter, Request, Response, status

from policy_advisor.api.credentials import get_user, verify_credentials
from policy_advisor.api.deps import CurrentUser, Services
from policy_advisor.api.errors import ApiError
from policy_advisor.api import one_time_links as links
from policy_advisor.api.schemas import (
    OneTimeLinkCheck,
    OneTimeLinkComplete,
    OneTimeLinkInfo,
    UsageOut,
    UsageRow,
    HealthOut,
    LoginRequest,
    PasswordResetNotice,
    SessionOut,
    UserOut,
)
from typing import Literal

from policy_advisor.telemetry import usage_totals
from policy_advisor.tenancy import Role, membership
from policy_advisor.api.sessions import (
    SESSION_COOKIE,
    clear_session_cookie,
    outlived_password,
    read_session,
    set_session_cookie,
)
from policy_advisor.api.user_keys import key_source_for
from policy_advisor.config import get_settings
from policy_advisor.logging_utils import log_event

router = APIRouter(prefix="/api", tags=["auth"])


def user_out(
    username: str, display_name: str, tenant_id: str | None = None, role: Role | None = None
) -> UserOut:
    source = key_source_for(username)
    return UserOut(
        username=username,
        display_name=display_name,
        advisor_ready=source is not None,
        key_source=source,
        tenant_id=tenant_id,
        role=role,
        recent_password_resets=[
            PasswordResetNotice(
                issued_by=notice.issued_by, completed_at=notice.completed_at.isoformat()
            )
            for notice in links.recent_resets(username)
        ],
    )


@router.get("/health", response_model=HealthOut)
def health(services: Services) -> HealthOut:
    return HealthOut(
        llm_configured=services.llm_configured(),
        shared_key_allowed=get_settings().allow_shared_anthropic_key,
    )


@router.post("/auth/login", response_model=UserOut)
def login(body: LoginRequest, response: Response, services: Services) -> UserOut:
    user = verify_credentials(body.username, body.password)
    if user is None:
        log_event(services.logger, "login_failed", username=body.username)
        raise ApiError(401, "invalid_credentials", "Username or password is incorrect.")
    member = membership(user.username)
    if member is None:
        log_event(services.logger, "login_without_tenant", username=user.username)
        raise ApiError(403, "no_tenant", "Your account is not in a firm yet. Ask an administrator.")
    set_session_cookie(response, user.username, member.tenant_id)
    log_event(
        services.logger, "login_succeeded", username=user.username, tenant_id=member.tenant_id
    )
    return user_out(user.username, user.display_name, member.tenant_id, member.role)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response)
    return response


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return user_out(user.username, user.display_name, user.tenant_id, user.role)


@router.get("/session", response_model=SessionOut)
def session(request: Request) -> SessionOut:
    """Who is logged in, if anyone: 200 either way so the client's first
    request on page load never produces a 401 in the browser console."""
    token = request.cookies.get(SESSION_COOKIE)
    session_claims = read_session(token) if token else None
    user = get_user(session_claims[0]) if session_claims else None
    if user is not None and token and outlived_password(token, user.password_changed_at):
        user = None
    member = membership(user.username) if user else None
    if user is None or member is None:
        return SessionOut(user=None)
    return SessionOut(
        user=user_out(user.username, user.display_name, member.tenant_id, member.role)
    )


@router.get("/usage", response_model=UsageOut)
def usage(
    user: CurrentUser,
    days: int = 30,
    scope: Literal["me", "tenant"] = "me",
) -> UsageOut:
    """What the ledger (docs/32) holds for this user over `days`; an admin may
    ask for the whole firm with `scope=tenant`. The database policies limit
    the rows to the caller's tenant whatever is asked."""
    if scope == "tenant" and user.role != "admin":
        raise ApiError(403, "role_forbidden", "Only a firm admin can see the firm's usage.")
    days = max(1, min(days, 366))
    totals = usage_totals(username=None if scope == "tenant" else user.username, days=days)
    return UsageOut(
        scope=scope,
        days=days,
        by_kind=[UsageRow(**{k: v for k, v in r.items()}) for r in totals["by_kind"]],
        by_matter=[UsageRow(**{k: v for k, v in r.items()}) for r in totals["by_matter"]],
    )


_LINK_INVALID = (
    "This link has expired or has already been used. Ask your administrator for a new one."
)


def _info(info: links.LinkInfo) -> OneTimeLinkInfo:
    return OneTimeLinkInfo(
        username=info.username,
        display_name=info.display_name,
        purpose=info.purpose,
        expires_at=info.expires_at.isoformat(),
    )


@router.post("/auth/one-time-link", response_model=OneTimeLinkInfo)
def check_one_time_link(body: OneTimeLinkCheck, services: Services) -> OneTimeLinkInfo:
    """Whose link this is, so the page can greet them. Consumes nothing.
    The token travels in the body, never the URL, so no access log holds it."""
    try:
        return _info(links.describe(body.token))
    except links.LinkInvalid:
        log_event(services.logger, "one_time_link_refused", step="check")
        raise ApiError(410, "link_invalid", _LINK_INVALID) from None


@router.post("/auth/one-time-link/complete", status_code=status.HTTP_204_NO_CONTENT)
def complete_one_time_link(body: OneTimeLinkComplete, services: Services) -> Response:
    """Set the password and spend the link; the user then logs in as usual.
    Every session from before this moment is refused from now on."""
    try:
        info = links.complete(body.token, body.password)
    except links.LinkInvalid:
        log_event(services.logger, "one_time_link_refused", step="complete")
        raise ApiError(410, "link_invalid", _LINK_INVALID) from None
    except links.WeakPassword as exc:
        raise ApiError(400, "weak_password", str(exc)) from None
    log_event(
        services.logger, "one_time_link_completed", username=info.username, purpose=info.purpose
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
