"""The firm's own settings (docs/37): residency, retention, and the
retention trail. Any member reads; an admin changes. The database's own
location bounds what residency may be asked for."""

from fastapi import APIRouter, Depends
from typing import Annotated

from policy_advisor import tenancy
from policy_advisor.api.credentials import UserRecord
from policy_advisor.api.deps import CurrentUser, require_role
from policy_advisor.api.errors import ApiError
from policy_advisor.api import one_time_links as links
from policy_advisor.api.credentials import UserExists
from policy_advisor.api.schemas import (
    InvitationCreate,
    OneTimeLinkOut,
    RetentionEventList,
    RetentionEventOut,
    TenantOut,
    TenantUpdate,
)
from policy_advisor import config
from policy_advisor.logging_utils import log_event
from policy_advisor.retention import retention_events
import logging

_logger = logging.getLogger("policy_advisor.api")

router = APIRouter(prefix="/api/tenant", tags=["tenant"])


def tenant_out(settings: tenancy.TenantSettings) -> TenantOut:
    deployment = config.get_settings()  # through the module: tests patch it there
    return TenantOut(
        tenant_id=settings.tenant_id,
        name=settings.name,
        residency=settings.residency,  # type: ignore[arg-type]
        retention_days_matter=settings.retention_days_matter,
        retention_days_firm=settings.retention_days_firm,
        deployment_residency=deployment.database_residency.strip().lower() or None,  # type: ignore[arg-type]
        retention_min_days=deployment.retention_min_days,
    )


@router.get("", response_model=TenantOut)
def my_tenant(user: CurrentUser) -> TenantOut:
    assert user.tenant_id is not None
    settings = tenancy.get_tenant(user.tenant_id)
    if settings is None:
        raise ApiError(404, "not_found", "Not found.")
    return tenant_out(settings)


@router.put("", response_model=TenantOut)
def update_my_tenant(
    body: TenantUpdate, user: Annotated[UserRecord, Depends(require_role("admin"))]
) -> TenantOut:
    assert user.tenant_id is not None
    fields = body.model_dump(exclude_unset=True)
    try:
        settings = tenancy.update_tenant(user.tenant_id, **fields)
    except tenancy.ResidencyNotHonoured as exc:
        raise ApiError(400, "residency_not_honoured", str(exc)) from None
    except tenancy.RetentionTooShort as exc:
        raise ApiError(400, "retention_too_short", str(exc)) from None
    except ValueError as exc:
        raise ApiError(400, "invalid_settings", str(exc)) from None
    return tenant_out(settings)


@router.get("/retention-events", response_model=RetentionEventList)
def my_retention_events(
    user: Annotated[UserRecord, Depends(require_role("admin", "lawyer"))],
) -> RetentionEventList:
    return RetentionEventList(
        events=[
            RetentionEventOut(
                id=r["id"],
                matter_id=r["matter_id"],
                action=r["action"],  # type: ignore[arg-type]
                reason=r["reason"],
                counts=r["counts"],
                actor=r["actor"],
                created_at=r["created_at"].isoformat() if r.get("created_at") else None,
            )
            for r in retention_events(user.tenant_id)
        ]
    )


def link_out(issued: links.IssuedLink) -> OneTimeLinkOut:
    return OneTimeLinkOut(
        username=issued.username,
        purpose=issued.purpose,
        token=issued.token,
        link_path=f"/#/set-password/{issued.token}",
        expires_at=issued.expires_at.isoformat(),
    )


@router.post("/invitations", response_model=OneTimeLinkOut, status_code=201)
def invite_member(
    body: InvitationCreate, user: Annotated[UserRecord, Depends(require_role("admin"))]
) -> OneTimeLinkOut:
    """An admin adds a colleague to their own firm (docs/43). The account has
    no password until the colleague opens the link."""
    assert user.tenant_id is not None
    try:
        issued = links.invite(
            body.username.strip(),
            body.display_name,
            body.role,
            user.tenant_id,
            created_by=user.username,
            email=body.email.strip(),
        )
    except UserExists:
        raise ApiError(409, "user_exists", "That username is taken.") from None
    except ValueError as exc:
        raise ApiError(400, "invalid_invitation", str(exc)) from None
    log_event(
        _logger,
        "invitation_created",
        admin=user.username,
        username=issued.username,
        tenant_id=user.tenant_id,
        role=body.role,
    )
    return link_out(issued)


@router.post("/users/{username}/reset-link", response_model=OneTimeLinkOut, status_code=201)
def reset_member_password(
    username: str, user: Annotated[UserRecord, Depends(require_role("admin"))]
) -> OneTimeLinkOut:
    """A reset link for a member of the admin's own firm; any other username
    is 404, so firms cannot learn each other's usernames. Another admin, or
    the caller, is 403: the operator resets admins (docs/43)."""
    assert user.tenant_id is not None
    try:
        issued = links.reset_link(username, user.tenant_id, created_by=user.username)
    except links.UserNotInTenant:
        raise ApiError(404, "user_not_found", "No such user in your firm.") from None
    except links.AdminTarget:
        raise ApiError(
            403,
            "admin_reset_by_operator",
            "An admin's password is reset by the system operator, not by another admin.",
        ) from None
    log_event(
        _logger,
        "reset_link_created",
        admin=user.username,
        username=username,
        tenant_id=user.tenant_id,
    )
    return link_out(issued)
