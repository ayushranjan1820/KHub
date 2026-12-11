from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.security import DEMO_USERS, User, current_user, issue_token

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str


class UserOut(BaseModel):
    user_id: str
    name: str
    title: str
    roles: list[str]
    allowed_levels: list[str]


class LoginResponse(BaseModel):
    access_token: str
    user: UserOut


def to_out(user: User) -> UserOut:
    return UserOut(**user.model_dump(), allowed_levels=user.allowed_levels)


@router.get("/users", response_model=list[UserOut])
def demo_users() -> list[UserOut]:
    """Personas for the login / persona switcher (demo only)."""
    return [to_out(u) for u in DEMO_USERS.values()]


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest) -> LoginResponse:
    user = DEMO_USERS.get(body.username)
    if user is None:
        raise HTTPException(401, "Unknown user")
    return LoginResponse(access_token=issue_token(user), user=to_out(user))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return to_out(user)
