from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentDefinitionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    display_name: str
    description: str
    agent_type: str
    default_llm_model: str | None
    system_prompt_version: str
    is_active: bool
    created_at: datetime


class AgentExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_definition_id: uuid.UUID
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


class ConversationSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_token: str
    user_id: uuid.UUID | None
    channel: str
    locale: str
    status: str
    context_json: dict[str, Any] = Field(default_factory=dict)
    last_activity_at: datetime
    created_at: datetime
