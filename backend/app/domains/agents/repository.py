from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFoundError
from app.db.base import utc_now
from app.domains.agents.models import (
    AgentDefinition,
    AgentExecution,
    AgentExecutionStep,
    AgentToolCall,
    ConversationMessage,
    ConversationSession,
)
from app.domains.operations.models import AuditLog

AGENT_CATALOG_META: dict[str, tuple[str, str, str]] = {
    "supervisor": (
        "Supervisor Agent",
        "Classifies intent, maintains context, and routes tasks to specialized commerce agents.",
        "ORCHESTRATOR",
    ),
    "product_discovery": (
        "Product Discovery Agent",
        "Queries PostgreSQL catalog with price, category, size, brand, and preference filters.",
        "DISCOVERY",
    ),
    "product_comparison": (
        "Product Comparison Agent",
        "Compares 2-3 products across INR prices, specs, ratings, and pros/cons.",
        "COMPARISON",
    ),
    "shopping_cart": (
        "Shopping Cart Agent",
        "Manages universal multi-merchant cart, stock validation, GST, and delivery totals.",
        "CART_GUARDRAIL",
    ),
    "user_memory": (
        "User Memory Agent",
        "Retrieves and persists shopper sizes, brands, categories, and budget in PostgreSQL.",
        "OPERATIONS",
    ),
    "customer_support": (
        "Customer Support Agent",
        "Checks orders, validates cancellations/returns, prepares refunds, and opens tickets.",
        "SUPPORT",
    ),
    "checkout_assistant": (
        "Checkout Preparation Agent",
        "Validates cart prices/stock and prepares immutable snapshots awaiting confirmation.",
        "CHECKOUT",
    ),
}


class AgentRepository:
    """Data-access repository for AI Agent definitions, sessions, executions, and feedback."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_agent_definitions(self, *, active_only: bool = True) -> list[AgentDefinition]:
        stmt = select(AgentDefinition).order_by(AgentDefinition.name.asc())
        if active_only:
            stmt = stmt.where(AgentDefinition.is_active.is_(True))
        return list((await self._session.execute(stmt)).scalars().all())

    async def ensure_agent_definition(self, agent_name: str) -> AgentDefinition:
        stmt = select(AgentDefinition).where(AgentDefinition.name == agent_name)
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            return existing

        display, desc, agent_type = AGENT_CATALOG_META.get(
            agent_name,
            (
                agent_name.replace("_", " ").title(),
                f"Commerce agent '{agent_name}'",
                "ORCHESTRATOR",
            ),
        )
        definition = AgentDefinition(
            name=agent_name,
            display_name=display,
            description=desc,
            agent_type=agent_type,
            is_active=True,
        )
        self._session.add(definition)
        await self._session.flush()
        return definition

    async def get_or_create_session(
        self,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        locale: str = "en-IN",
    ) -> ConversationSession:
        token = str(session_id)
        stmt = (
            select(ConversationSession)
            .where(ConversationSession.session_token == token)
            .options(selectinload(ConversationSession.messages))
        )
        conv = (await self._session.execute(stmt)).scalar_one_or_none()
        if conv is not None:
            conv.last_activity_at = utc_now()
            if conv.user_id is None:
                conv.user_id = user_id
            return conv

        conv = ConversationSession(
            id=session_id,
            session_token=token,
            user_id=user_id,
            channel="WEB",
            locale=locale,
            status="ACTIVE",
            context_json={},
            last_activity_at=utc_now(),
        )
        self._session.add(conv)
        await self._session.flush()
        return conv

    async def list_recent_messages(
        self, session_db_id: uuid.UUID, *, limit: int = 10
    ) -> list[ConversationMessage]:
        stmt = (
            select(ConversationMessage)
            .where(ConversationMessage.session_id == session_db_id)
            .order_by(ConversationMessage.created_at.desc())
            .limit(limit)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        rows.reverse()
        return rows

    async def append_message(
        self,
        *,
        session_db_id: uuid.UUID,
        role: str,
        content: str,
        language_code: str = "en-IN",
        metadata_json: dict[str, Any] | None = None,
    ) -> ConversationMessage:
        msg = ConversationMessage(
            session_id=session_db_id,
            role=role,
            content=content,
            language_code=language_code,
            modality="TEXT",
            metadata_json=metadata_json or {},
        )
        self._session.add(msg)
        await self._session.flush()
        return msg

    async def record_execution(
        self,
        *,
        session_db_id: uuid.UUID,
        user_id: uuid.UUID,
        agent_name: str,
        user_request: str,
        status: str,
        selected_llm: str | None,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        estimated_cost_usd: Decimal | None,
        duration_ms: int,
        error_message: str | None,
        started_at: datetime,
        completed_at: datetime,
        steps_trace: list[dict[str, Any]],
        tool_results: list[dict[str, Any]],
    ) -> AgentExecution:
        definition = await self.ensure_agent_definition(agent_name)

        db_status = (
            status
            if status
            in {
                "QUEUED",
                "RUNNING",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                "TIMED_OUT",
            }
            else "COMPLETED"
        )

        execution = AgentExecution(
            agent_definition_id=definition.id,
            session_id=session_db_id,
            user_id=user_id,
            agent_name=agent_name,
            user_request=user_request,
            status=db_status,
            selected_llm=selected_llm,
            prompt_tokens=max(prompt_tokens, 0),
            completion_tokens=max(completion_tokens, 0),
            total_tokens=max(total_tokens, 0),
            estimated_cost_usd=estimated_cost_usd,
            duration_ms=max(duration_ms, 0),
            error_message=error_message,
            started_at=started_at,
            completed_at=completed_at,
        )
        self._session.add(execution)
        await self._session.flush()

        step_id_by_node: dict[str, uuid.UUID] = {}
        for idx, step in enumerate(steps_trace, start=1):
            step_row = AgentExecutionStep(
                execution_id=execution.id,
                step_number=idx,
                node_name=str(step.get("node_name", "unknown"))[:100],
                status=step.get("status", "COMPLETED"),
                input_json=step.get("input_json") or {},
                output_json=step.get("output_json") or {},
                tokens_used=int(step.get("tokens_used", 0)),
                duration_ms=step.get("duration_ms"),
                error_message=step.get("error_message"),
                started_at=started_at,
                completed_at=completed_at,
            )
            self._session.add(step_row)
            await self._session.flush()
            step_id_by_node[step_row.node_name] = step_row.id

        for tool_call in tool_results:
            tc_status = tool_call.get("status", "SUCCESS")
            if tc_status not in {"SUCCESS", "FAILED", "TIMEOUT", "DENIED"}:
                tc_status = "SUCCESS"
            self._session.add(
                AgentToolCall(
                    execution_id=execution.id,
                    step_id=step_id_by_node.get(agent_name),
                    tool_name=str(tool_call.get("tool_name", "unknown"))[:120],
                    tool_server="local_mcp_registry",
                    request_payload=tool_call.get("input") or {},
                    response_payload=tool_call.get("output") or {},
                    status=tc_status,
                    duration_ms=tool_call.get("duration_ms"),
                    error_message=tool_call.get("error"),
                )
            )

        await self._session.commit()
        return await self.get_execution_detail(execution.id)

    async def get_session_with_history(self, session_id: uuid.UUID) -> ConversationSession:
        stmt = (
            select(ConversationSession)
            .where(
                (ConversationSession.id == session_id)
                | (ConversationSession.session_token == str(session_id))
            )
            .options(
                selectinload(ConversationSession.messages),
                selectinload(ConversationSession.executions),
            )
        )
        conv = (await self._session.execute(stmt)).scalar_one_or_none()
        if conv is None:
            raise NotFoundError(f"Agent conversation session '{session_id}' was not found.")
        return conv

    async def get_execution_detail(self, execution_id: uuid.UUID) -> AgentExecution:
        stmt = (
            select(AgentExecution)
            .where(AgentExecution.id == execution_id)
            .options(
                selectinload(AgentExecution.steps),
                selectinload(AgentExecution.tool_calls),
            )
        )
        execution = (await self._session.execute(stmt)).scalar_one_or_none()
        if execution is None:
            raise NotFoundError(f"Agent execution '{execution_id}' was not found.")
        return execution

    async def record_feedback(
        self,
        *,
        execution_id: uuid.UUID,
        user_id: uuid.UUID,
        rating: int,
        helpful: bool,
        comment: str | None = None,
    ) -> AuditLog:
        await self.get_execution_detail(execution_id)
        entry = AuditLog(
            actor_type="USER",
            actor_id=str(user_id),
            action="AGENT_FEEDBACK",
            resource_type="agent_execution",
            resource_id=str(execution_id),
            metadata_json={
                "rating": rating,
                "helpful": helpful,
                "comment": comment,
            },
        )
        self._session.add(entry)
        await self._session.commit()
        await self._session.refresh(entry)
        return entry

    async def get_execution_by_id(self, execution_id: uuid.UUID) -> AgentExecution | None:
        return await self._session.get(AgentExecution, execution_id)

    async def get_session_by_token(self, session_token: str) -> ConversationSession | None:
        stmt = select(ConversationSession).where(ConversationSession.session_token == session_token)
        return (await self._session.execute(stmt)).scalar_one_or_none()
