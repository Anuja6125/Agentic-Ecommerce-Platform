from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.auth import RequiredShopperAuth, issue_demo_token, revoke_demo_session
from app.core.config import get_settings
from app.core.errors import NotFoundError
from app.db.session import DbSession
from app.domains.users.models import User
from app.domains.users.repository import UserRepository
from app.domains.users.schemas import UserDetailResponse

router = APIRouter(prefix="/auth", tags=["1. Omnichannel Gateway & Session"])


class DemoLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID | None = None
    email: str | None = Field(default=None, max_length=255)
    channel: Literal["web", "mobile", "api"] = "web"


class DemoLoginResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    auth_mode: str = "DEMO_MODE"
    is_demo_auth: bool = True
    disclaimer: str = (
        "Demo session token for local/sandbox demonstration only. "
        "Production deployments require verified OIDC/Cognito authentication."
    )
    user: UserDetailResponse


class AuthMeResponse(BaseModel):
    user_id: uuid.UUID
    channel: str
    auth_mode: str
    is_demo_auth: bool
    user: UserDetailResponse


@router.post(
    "/demo-login",
    response_model=DemoLoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Issue a signed demo shopper session token (non-production)",
)
async def demo_login(
    payload: DemoLoginRequest,
    request: Request,
    session: DbSession,
) -> DemoLoginResponse:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    repo = UserRepository(session)

    user: User | None = None
    if payload.user_id is not None:
        user = await repo.get_user_by_id(payload.user_id)
    elif payload.email:
        res = await session.execute(
            select(User).where(
                User.email == payload.email.strip().lower(),
                User.deleted_at.is_(None),
            )
        )
        u_obj = res.scalar_one_or_none()
        if u_obj is not None:
            user = await repo.get_user_by_id(u_obj.id)
    else:
        users = await repo.list_users(limit=1, offset=0)
        if users:
            user = users[0]

    if user is None or not user.is_active:
        raise NotFoundError("Requested demo shopper account was not found or is inactive.")

    token, _jti, expires_in = issue_demo_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        channel=payload.channel,
        settings=settings,
    )
    return DemoLoginResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserDetailResponse.model_validate(user),
    )


@router.get(
    "/me",
    response_model=AuthMeResponse,
    summary="Inspect the currently authenticated shopper session",
)
async def get_current_shopper(
    auth: RequiredShopperAuth,
    session: DbSession,
) -> AuthMeResponse:
    repo = UserRepository(session)
    user = await repo.get_user_by_id(auth.user_id)
    return AuthMeResponse(
        user_id=auth.user_id,
        channel=auth.channel,
        auth_mode=auth.auth_mode,
        is_demo_auth=auth.is_demo,
        user=UserDetailResponse.model_validate(user),
    )


@router.post(
    "/logout",
    summary="Revoke the active demo session JWT immediately",
)
async def logout_shopper(
    auth: RequiredShopperAuth,
    request: Request,
) -> dict[str, str]:
    await revoke_demo_session(request, jti=auth.jti, exp=auth.exp)
    return {"status": "signed_out", "jti": auth.jti}
