from __future__ import annotations

from fastapi import APIRouter, Request

from app.modules.multi_agent_orchestrator.schemas import (
    OrchestratorStatusResponse,
    RoutePreviewRequest,
    RoutePreviewResponse,
)

router = APIRouter(prefix="/orchestrator", tags=["3. Multi-Agent Orchestrator"])


@router.get(
    "/status",
    response_model=OrchestratorStatusResponse,
    summary="Orchestrator module status",
)
async def orchestrator_status(request: Request) -> OrchestratorStatusResponse:
    return request.app.state.container.multi_agent_orchestrator.get_status()


@router.post(
    "/route-preview",
    response_model=RoutePreviewResponse,
    summary="Execute foundational LangGraph intent routing without external LLM calls",
)
async def route_preview(payload: RoutePreviewRequest, request: Request) -> RoutePreviewResponse:
    return request.app.state.container.multi_agent_orchestrator.preview_route(payload)
