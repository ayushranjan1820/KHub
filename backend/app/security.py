"""Users, roles, access levels and JWT auth.

This module alone decides what a user may see. Retrievers receive `user.allowed_levels` as a query
parameter; the LLM never decides access. Demo users stand in for an OIDC provider.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.config import get_settings

ALGORITHM = "HS256"


class AccessLevel(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"


ROLE_CLEARANCE: dict[str, list[AccessLevel]] = {
    "analyst": [AccessLevel.PUBLIC, AccessLevel.INTERNAL, AccessLevel.CONFIDENTIAL],
    "risk_partner": list(AccessLevel),
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "analyst": {"decision:draft"},
    "risk_partner": {"decision:draft", "decision:approve", "ingest:run", "review:resolve"},
}


class User(BaseModel):
    user_id: str
    name: str
    title: str
    roles: list[str]

    @property
    def allowed_levels(self) -> list[str]:
        levels = {level for role in self.roles for level in ROLE_CLEARANCE.get(role, [])}
        return [level.value for level in AccessLevel if level in levels]

    def can(self, permission: str) -> bool:
        return any(permission in ROLE_PERMISSIONS.get(role, set()) for role in self.roles)


DEMO_USERS: dict[str, User] = {
    "priya.analyst": User(user_id="priya.analyst", name="Priya Sharma", title="Procurement Analyst", roles=["analyst"]),
    "arjun.partner": User(user_id="arjun.partner", name="Arjun Mehta", title="Risk Partner", roles=["risk_partner"]),
}


def issue_token(user: User) -> str:
    settings = get_settings()
    payload = {
        "sub": user.user_id,
        "roles": user.roles,
        "exp": datetime.now(UTC) + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def verify_token(token: str) -> User:
    """Raises jwt.InvalidTokenError on a bad, expired or unknown-user token."""
    payload = jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
    user = DEMO_USERS.get(payload["sub"])
    if user is None:
        raise jwt.InvalidTokenError("Unknown user")
    return user


_bearer = HTTPBearer(auto_error=False)


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    try:
        return verify_token(creds.credentials)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from exc


def require(permission: str):
    """Dependency factory: the current user must hold `permission`."""

    def dependency(user: User = Depends(current_user)) -> User:
        if not user.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires permission {permission}")
        return user

    return dependency
