from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    COST_TYPE,
    EMBEDDING_DIMENSIONS,
    MONEY_TYPE,
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class AgentDefinition(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Registered AI agent specification in the multi-agent commerce graph."""

    __tablename__ = "agent_definitions"
    __table_args__ = (
        CheckConstraint(
            "agent_type IN ('ORCHESTRATOR', 'DISCOVERY', 'COMPARISON', 'CART_GUARDRAIL', "
            "'CHECKOUT', 'ORDER_TRACKING', 'RETURNS', 'SUPPORT', 'OPERATIONS')",
            name="valid_agent_type",
        ),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    agent_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    default_llm_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    system_prompt_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="v1.0", server_default="v1.0"
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    executions: Mapped[list[AgentExecution]] = relationship(back_populates="agent_definition")


class ConversationSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent omnichannel shopper conversation session (mirrors Redis hot state)."""

    __tablename__ = "conversation_sessions"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('WEB', 'MOBILE_WEB', 'WHATSAPP', 'VOICE', 'API')",
            name="valid_channel",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'CLOSED', 'EXPIRED')",
            name="valid_session_status",
        ),
        Index("ix_conversation_sessions_user_status", "user_id", "status"),
    )

    session_token: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    channel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="WEB", server_default="WEB", index=True
    )
    locale: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default="en-IN"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ACTIVE", server_default="ACTIVE", index=True
    )
    context_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    executions: Mapped[list[AgentExecution]] = relationship(back_populates="session")


class ConversationMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Turn-by-turn multimodal message log with pgvector embedding support."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('USER', 'ASSISTANT', 'SYSTEM', 'TOOL')",
            name="valid_message_role",
        ),
        CheckConstraint(
            "modality IN ('TEXT', 'VOICE', 'IMAGE', 'MULTIMODAL')",
            name="valid_message_modality",
        ),
        Index("ix_conversation_messages_session_created", "session_id", "created_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversation_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    language_code: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default="en-IN"
    )
    modality: Mapped[str] = mapped_column(
        String(20), nullable=False, default="TEXT", server_default="TEXT"
    )
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), nullable=True
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    session: Mapped[ConversationSession] = relationship(back_populates="messages")


class AgentExecution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """End-to-end execution telemetry for an AI agent invocation."""

    __tablename__ = "agent_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', 'TIMED_OUT')",
            name="valid_execution_status",
        ),
        CheckConstraint("prompt_tokens >= 0", name="non_neg_prompt_tokens"),
        CheckConstraint("completion_tokens >= 0", name="non_neg_completion_tokens"),
        CheckConstraint("total_tokens >= 0", name="non_neg_total_tokens"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="non_neg_duration_ms"),
        Index("ix_agent_executions_agent_status_started", "agent_name", "status", "started_at"),
    )

    agent_definition_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definitions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    user_request: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="QUEUED", server_default="QUEUED", index=True
    )
    selected_llm: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(COST_TYPE, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trigger_type: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    trigger_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    actions_proposed_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    actions_executed_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    estimated_financial_impact_inr: Mapped[Decimal | None] = mapped_column(
        MONEY_TYPE, nullable=True
    )
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failure_class: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dead_lettered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    agent_definition: Mapped[AgentDefinition] = relationship(back_populates="executions")
    session: Mapped[ConversationSession | None] = relationship(back_populates="executions")
    steps: Mapped[list[AgentExecutionStep]] = relationship(
        back_populates="execution", cascade="all, delete-orphan"
    )
    tool_calls: Mapped[list[AgentToolCall]] = relationship(
        back_populates="execution", cascade="all, delete-orphan"
    )


class AgentExecutionStep(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-node LangGraph execution trace step."""

    __tablename__ = "agent_execution_steps"
    __table_args__ = (
        CheckConstraint("step_number >= 1", name="positive_step_number"),
        CheckConstraint(
            "status IN ('STARTED', 'COMPLETED', 'FAILED', 'SKIPPED')",
            name="valid_step_status",
        ),
        CheckConstraint("tokens_used >= 0", name="non_neg_tokens_used"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="non_neg_step_duration"),
        Index("ix_agent_execution_steps_exec_step", "execution_id", "step_number"),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    node_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="STARTED", server_default="STARTED"
    )
    input_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    output_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    execution: Mapped[AgentExecution] = relationship(back_populates="steps")


class AgentToolCall(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audit record of MCP or internal tool invocations performed during agent execution."""

    __tablename__ = "agent_tool_calls"
    __table_args__ = (
        CheckConstraint(
            "status IN ('SUCCESS', 'FAILED', 'TIMEOUT', 'DENIED')",
            name="valid_tool_call_status",
        ),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="non_neg_tool_duration"),
        Index("ix_agent_tool_calls_tool_status", "tool_name", "status"),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_executions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_execution_steps.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    tool_server: Mapped[str | None] = mapped_column(String(120), nullable=True)
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    response_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="SUCCESS", server_default="SUCCESS"
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    called_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    execution: Mapped[AgentExecution] = relationship(back_populates="tool_calls")
