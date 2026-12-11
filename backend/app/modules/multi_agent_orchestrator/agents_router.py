from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user
from app.db.session import DbSession
from app.domains.agents.repository import AgentRepository
from app.modules.multi_agent_orchestrator.agents_schemas import (
    AgentChatRequest,
    AgentChatResponse,
    AgentExecutionDetailResponse,
    AgentFeedbackRequest,
    AgentFeedbackResponse,
    AgentHealthResponse,
    AgentSessionDetailResponse,
    ExecutionStepItem,
    ExecutionToolCallItem,
    SessionExecutionBrief,
    SessionMessageItem,
)
from app.modules.multi_agent_orchestrator.graph import MultiAgentCommerceEngine
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY

router = APIRouter(prefix="/agents", tags=["3. Multi-Agent Orchestrator"])


def _get_engine(request: Request) -> MultiAgentCommerceEngine:
    return request.app.state.agent_engine


@router.post(
    "/chat",
    response_model=AgentChatResponse,
    summary="Send a natural-language shopping message to the LangGraph multi-agent engine",
)
async def agent_chat(
    payload: AgentChatRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> AgentChatResponse:
    assert_actor_owns_user(auth, payload.user_id)
    engine = _get_engine(request)
    result = await engine.execute_chat(
        db_session=session,
        user_id=payload.user_id,
        session_id=payload.session_id,
        message=payload.message,
        language=payload.language,
    )
    return AgentChatResponse(**result)


@router.get(
    "/sessions/{session_id}",
    response_model=AgentSessionDetailResponse,
    summary="Retrieve conversation messages and execution history for an agent session",
)
async def get_agent_session(
    session_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> AgentSessionDetailResponse:
    repo = AgentRepository(session)
    conv = await repo.get_session_with_history(session_id)
    if conv.user_id is not None:
        assert_actor_owns_user(auth, conv.user_id)
    messages = sorted(conv.messages, key=lambda m: m.created_at)
    executions = sorted(conv.executions, key=lambda e: e.started_at, reverse=True)
    return AgentSessionDetailResponse(
        id=conv.id,
        session_token=conv.session_token,
        user_id=conv.user_id,
        channel=conv.channel,
        locale=conv.locale,
        status=conv.status,
        last_activity_at=conv.last_activity_at,
        created_at=conv.created_at,
        messages=[SessionMessageItem.model_validate(m) for m in messages],
        executions=[SessionExecutionBrief.model_validate(e) for e in executions],
    )


@router.get(
    "/executions/{execution_id}",
    response_model=AgentExecutionDetailResponse,
    summary="Inspect detailed LangGraph execution telemetry, steps, and tool calls",
)
async def get_agent_execution(
    execution_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> AgentExecutionDetailResponse:
    repo = AgentRepository(session)
    ex = await repo.get_execution_detail(execution_id)
    if ex.user_id is not None:
        assert_actor_owns_user(auth, ex.user_id)
    steps = sorted(ex.steps, key=lambda s: s.step_number)
    tools = sorted(ex.tool_calls, key=lambda t: t.called_at)
    return AgentExecutionDetailResponse(
        id=ex.id,
        session_id=ex.session_id,
        user_id=ex.user_id,
        agent_name=ex.agent_name,
        user_request=ex.user_request,
        status=ex.status,
        selected_llm=ex.selected_llm,
        prompt_tokens=ex.prompt_tokens,
        completion_tokens=ex.completion_tokens,
        total_tokens=ex.total_tokens,
        estimated_cost_usd=ex.estimated_cost_usd,
        duration_ms=ex.duration_ms,
        error_message=ex.error_message,
        started_at=ex.started_at,
        completed_at=ex.completed_at,
        steps=[ExecutionStepItem.model_validate(s) for s in steps],
        tool_calls=[ExecutionToolCallItem.model_validate(t) for t in tools],
    )


@router.get(
    "/health",
    response_model=AgentHealthResponse,
    summary="Check LangGraph engine, LiteLLM provider config, MCP tools, and DB readiness",
)
async def agents_health(request: Request) -> AgentHealthResponse:
    engine = _get_engine(request)
    db_health = await request.app.state.db.check_health()
    db_status = str(db_health.get("status", "unhealthy"))
    overall = "healthy" if db_status == "healthy" else "degraded"
    return AgentHealthResponse(
        status=overall,
        langgraph_compiled=True,
        agents=[
            "supervisor",
            "product_discovery",
            "product_comparison",
            "shopping_cart",
            "checkout_assistant",
            "user_memory",
            "customer_support",
        ],
        mcp_ready_tools=sorted(MCP_TOOL_REGISTRY.keys()),
        llm=engine.llm_gateway.provider_status(),
        database_status=db_status,
    )


@router.post(
    "/feedback",
    response_model=AgentFeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record user quality feedback for a completed agent execution",
)
async def submit_agent_feedback(
    payload: AgentFeedbackRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> AgentFeedbackResponse:
    assert_actor_owns_user(auth, payload.user_id)
    repo = AgentRepository(session)
    entry = await repo.record_feedback(
        execution_id=payload.execution_id,
        user_id=payload.user_id,
        rating=payload.rating,
        helpful=payload.helpful,
        comment=payload.comment,
    )
    return AgentFeedbackResponse(
        feedback_id=entry.id,
        execution_id=payload.execution_id,
        user_id=payload.user_id,
        rating=payload.rating,
        helpful=payload.helpful,
        recorded_at=entry.created_at,
    )
