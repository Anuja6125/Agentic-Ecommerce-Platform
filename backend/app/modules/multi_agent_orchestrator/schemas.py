from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor

CommerceIntent = Literal[
    "discovery",
    "comparison",
    "cart",
    "checkout",
    "order_tracking",
    "returns_refunds",
    "general",
]


class RoutePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=3, max_length=64)
    utterance: str = Field(..., min_length=1, max_length=2000)


class RoutePreviewResponse(BaseModel):
    session_id: str
    detected_intent: CommerceIntent
    target_agent_node: str
    graph_nodes_executed: list[str]
    llm_invoked: bool = False
    note: str


class OrchestratorStatusResponse(BaseModel):
    module: ModuleDescriptor
    langgraph_compiled: bool
    graph_nodes: list[str]
    litellm_configured: bool
    litellm_model: str | None
