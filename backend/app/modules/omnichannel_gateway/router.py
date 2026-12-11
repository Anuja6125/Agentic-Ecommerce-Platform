from __future__ import annotations

from fastapi import APIRouter, Request, status

from app.modules.omnichannel_gateway.schemas import (
    GatewayStatusResponse,
    SessionCreateRequest,
    SessionEnvelope,
)

router = APIRouter(prefix="/gateway", tags=["1. Omnichannel Gateway & Session"])


@router.get("/status", response_model=GatewayStatusResponse, summary="Gateway module status")
async def gateway_status(request: Request) -> GatewayStatusResponse:
    return request.app.state.container.omnichannel_gateway.get_status()


@router.post(
    "/sessions",
    response_model=SessionEnvelope,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Redis-backed conversational commerce session",
)
async def create_session(payload: SessionCreateRequest, request: Request) -> SessionEnvelope:
    return await request.app.state.container.omnichannel_gateway.create_session(payload)


@router.get(
    "/sessions/{session_id}",
    response_model=SessionEnvelope,
    summary="Fetch an active session from Redis",
)
async def get_session(session_id: str, request: Request) -> SessionEnvelope:
    return await request.app.state.container.omnichannel_gateway.get_session(session_id)
