from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user
from app.db.session import DbSession
from app.domains.users.repository import UserRepository
from app.domains.users.schemas import (
    UserCreateRequest,
    UserDetailResponse,
    UserPreferenceResponse,
    UserPreferenceUpdateRequest,
)

router = APIRouter(prefix="/users", tags=["4. User Memory & Preference Engine"])


@router.post(
    "",
    response_model=UserDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a shopper account with optional profile, addresses, preferences, and consents",
)
async def create_user(
    payload: UserCreateRequest,
    session: DbSession,
) -> UserDetailResponse:
    repo = UserRepository(session)
    user = await repo.create_user(payload)
    return UserDetailResponse.model_validate(user)


@router.get(
    "",
    response_model=list[UserDetailResponse],
    summary="List active shopper accounts with profiles and preferences",
)
async def list_users(
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[UserDetailResponse]:
    repo = UserRepository(session)
    users = await repo.list_users(limit=limit, offset=offset)
    return [UserDetailResponse.model_validate(u) for u in users]


@router.get(
    "/{user_id}",
    response_model=UserDetailResponse,
    summary="Fetch a shopper account including profile, addresses, preferences, and consents",
)
async def get_user(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UserDetailResponse:
    assert_actor_owns_user(auth, user_id)
    repo = UserRepository(session)
    user = await repo.get_user_by_id(user_id)
    return UserDetailResponse.model_validate(user)


@router.patch(
    "/{user_id}/preferences",
    response_model=UserPreferenceResponse,
    summary="Update persistent shopper preferences (sizes, brands, language, budget)",
)
async def update_user_preferences(
    user_id: uuid.UUID,
    payload: UserPreferenceUpdateRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UserPreferenceResponse:
    assert_actor_owns_user(auth, user_id)
    repo = UserRepository(session)
    pref = await repo.update_preferences(user_id, payload)
    return UserPreferenceResponse.model_validate(pref)


@router.delete(
    "/{user_id}",
    summary="Soft-delete a shopper account (Google Play account deletion requirement)",
)
async def delete_user_account(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> dict[str, str]:
    assert_actor_owns_user(auth, user_id)
    repo = UserRepository(session)
    user = await repo.get_user_by_id(user_id)
    from app.db.base import utc_now

    user.is_active = False
    user.deleted_at = utc_now()
    await session.flush()
    return {"status": "deleted", "user_id": str(user_id)}
