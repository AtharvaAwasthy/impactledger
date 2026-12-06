from datetime import datetime, timedelta, timezone
from typing import Callable

import jwt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_jwt_secret_key
from app.database import get_db
from app.models import OrganizationMembership, User


JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
VALID_ORGANIZATION_ROLES = frozenset({"owner", "admin", "finance", "viewer"})


def create_access_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, get_jwt_secret_key(), algorithm=JWT_ALGORITHM)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the active user identified by the Authorization bearer token."""
    if not authorization:
        raise _unauthorized()

    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise _unauthorized()

    try:
        claims = jwt.decode(
            token.strip(),
            get_jwt_secret_key(),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError:
        raise _unauthorized() from None

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.isdecimal():
        raise _unauthorized()

    user = db.get(User, int(subject))
    if user is None or not user.is_active:
        raise _unauthorized()

    return user


def load_organization_membership(
    db: Session,
    current_user: User,
    organization_id: int,
) -> OrganizationMembership:
    """Load membership for the authenticated user and requested organization."""
    membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == current_user.id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not a member of this organization",
        )
    return membership


def get_organization_membership(
    organization_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrganizationMembership:
    """FastAPI dependency for the organization_id path or query parameter."""
    return load_organization_membership(db, current_user, organization_id)


def require_org_role(*allowed_roles: str) -> Callable:
    """Build a dependency that checks a member's role for one organization."""
    if not allowed_roles or not set(allowed_roles).issubset(VALID_ORGANIZATION_ROLES):
        raise ValueError("At least one valid organization role is required")

    allowed = frozenset(allowed_roles)

    def check_role(
        membership: OrganizationMembership = Depends(get_organization_membership),
    ) -> OrganizationMembership:
        return ensure_membership_role(membership, *allowed)

    return check_role


def ensure_membership_role(
    membership: OrganizationMembership,
    *allowed_roles: str,
) -> OrganizationMembership:
    """Check a loaded membership, including when org ID comes from a body."""
    if not allowed_roles or not set(allowed_roles).issubset(VALID_ORGANIZATION_ROLES):
        raise ValueError("At least one valid organization role is required")
    if membership.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient organization role",
        )
    return membership


# Owners have full access. Admins manage administrative, project, and account
# operations. Finance members manage financial operations. Every role can read.
require_owner = require_org_role("owner")
require_admin = require_org_role("owner", "admin")
require_finance = require_org_role("owner", "finance")
require_viewer = require_org_role("owner", "admin", "finance", "viewer")
