from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    message: str = Field(..., min_length=1, max_length=2000)
    language: str = Field(default="en", min_length=2, max_length=16)


class AgentChatResponse(BaseModel):
    execution_id: uuid.UUID
    session_id: uuid.UUID
    intent: str
    agent: str
    message: str
    products: list[dict[str, Any]] = Field(default_factory=list)
    comparison: dict[str, Any] | None = None
    cart: dict[str, Any] | None = None
    actions: list[dict[str, Any]] = Field(default_factory=list)
    tool_results: list[dict[str, Any]] = Field(default_factory=list)
    mode: Literal["live_llm", "deterministic_demo"]
    model_provider: str
    model_name: str | None = None
    execution_status: str
    duration_ms: int
    errors: list[str] = Field(default_factory=list)


class SessionMessageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: str
    content: str
    language_code: str
    modality: str
    metadata_json: dict[str, Any]
    created_at: datetime


class SessionExecutionBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_name: str
    user_request: str
    status: str
    selected_llm: str | None
    total_tokens: int
    duration_ms: int | None
    error_message: str | None
    started_at: datetime


class AgentSessionDetailResponse(BaseModel):
    id: uuid.UUID
    session_token: str
    user_id: uuid.UUID | None
    channel: str
    locale: str
    status: str
    last_activity_at: datetime
    created_at: datetime
    messages: list[SessionMessageItem] = Field(default_factory=list)
    executions: list[SessionExecutionBrief] = Field(default_factory=list)


class ExecutionStepItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    step_number: int
    node_name: str
    status: str
    input_json: dict[str, Any]
    output_json: dict[str, Any]
    tokens_used: int
    duration_ms: int | None
    error_message: str | None


class ExecutionToolCallItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tool_name: str
    tool_server: str | None
    request_payload: dict[str, Any]
    response_payload: dict[str, Any]
    status: str
    duration_ms: int | None
    error_message: str | None
    called_at: datetime


class AgentExecutionDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID | None
    user_id: uuid.UUID | None
    agent_name: str
    user_request: str
    status: str
    selected_llm: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: Decimal | None
    duration_ms: int | None
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None
    steps: list[ExecutionStepItem] = Field(default_factory=list)
    tool_calls: list[ExecutionToolCallItem] = Field(default_factory=list)


class AgentHealthResponse(BaseModel):
    status: Literal["healthy", "degraded"]
    langgraph_compiled: bool
    agents: list[str]
    mcp_ready_tools: list[str]
    llm: dict[str, Any]
    database_status: str


class AgentFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execution_id: uuid.UUID
    user_id: uuid.UUID
    rating: int = Field(..., ge=1, le=5)
    helpful: bool = True
    comment: str | None = Field(default=None, max_length=1000)


class AgentFeedbackResponse(BaseModel):
    feedback_id: uuid.UUID
    execution_id: uuid.UUID
    user_id: uuid.UUID
    rating: int
    helpful: bool
    recorded_at: datetime
