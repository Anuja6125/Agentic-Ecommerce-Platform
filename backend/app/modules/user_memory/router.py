from __future__ import annotations

from fastapi import APIRouter, Request

from app.modules.user_memory.schemas import (
    PreferenceValidationResponse,
    UserMemoryStatusResponse,
    UserPreferenceProfile,
)

router = APIRouter(prefix="/memory", tags=["4. User Memory & Preference Engine"])


@router.get("/status", response_model=UserMemoryStatusResponse, summary="User memory module status")
async def memory_status(request: Request) -> UserMemoryStatusResponse:
    return request.app.state.container.user_memory.get_status()


@router.post(
    "/preferences/validate",
    response_model=PreferenceValidationResponse,
    summary="Validate a user preference profile against strict module contracts",
)
async def validate_preferences(
    payload: UserPreferenceProfile, request: Request
) -> PreferenceValidationResponse:
    return request.app.state.container.user_memory.validate_preferences(payload)
