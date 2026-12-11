from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.core.config import Settings
from app.core.schemas import ModuleDescriptor
from app.modules.multi_agent_orchestrator.schemas import (
    CommerceIntent,
    OrchestratorStatusResponse,
    RoutePreviewRequest,
    RoutePreviewResponse,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="multi_agent_orchestrator",
    name="Multi-Agent Orchestrator",
    number=3,
    api_prefix="/api/v1/orchestrator",
    database_schema=None,
    stage="foundation",
    responsibility=(
        "Coordinates specialized shopping, comparison, checkout, tracking, and returns "
        "agents via LangGraph state machines and LiteLLM provider abstraction."
    ),
    extraction_target="agent-orchestrator-service",
)


class OrchestratorState(TypedDict):
    utterance: str
    intent: CommerceIntent
    target_agent: str
    trace: list[str]


def _classify_intent_node(state: OrchestratorState) -> OrchestratorState:
    text = state["utterance"].lower()
    if any(word in text for word in ("return", "refund", "exchange", "cancel")):
        intent: CommerceIntent = "returns_refunds"
        target = "returns_agent"
    elif any(word in text for word in ("track", "delivery", "where is my order", "status")):
        intent = "order_tracking"
        target = "order_tracking_agent"
    elif any(word in text for word in ("checkout", "pay", "upi", "buy now")):
        intent = "checkout"
        target = "checkout_agent"
    elif any(word in text for word in ("cart", "add to bag", "remove")):
        intent = "cart"
        target = "cart_guardrail_agent"
    elif any(word in text for word in ("compare", "vs", "cheaper", "difference")):
        intent = "comparison"
        target = "comparison_agent"
    elif any(word in text for word in ("find", "search", "show", "buy", "under", "best")):
        intent = "discovery"
        target = "discovery_agent"
    else:
        intent = "general"
        target = "concierge_agent"

    return {
        "utterance": state["utterance"],
        "intent": intent,
        "target_agent": target,
        "trace": [*state["trace"], "intent_router"],
    }


def _dispatch_boundary_node(state: OrchestratorState) -> OrchestratorState:
    return {
        **state,
        "trace": [*state["trace"], f"handoff:{state['target_agent']}"],
    }


class MultiAgentOrchestratorService:
    """Compiles the foundational LangGraph topology and exposes LiteLLM readiness."""

    REGISTERED_NODES = [
        "intent_router",
        "discovery_agent",
        "comparison_agent",
        "cart_guardrail_agent",
        "checkout_agent",
        "order_tracking_agent",
        "returns_agent",
    ]

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        builder = StateGraph(OrchestratorState)
        builder.add_node("intent_router", _classify_intent_node)
        builder.add_node("dispatch_boundary", _dispatch_boundary_node)
        builder.add_edge(START, "intent_router")
        builder.add_edge("intent_router", "dispatch_boundary")
        builder.add_edge("dispatch_boundary", END)
        self._graph = builder.compile()

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> OrchestratorStatusResponse:
        return OrchestratorStatusResponse(
            module=MODULE_DESCRIPTOR,
            langgraph_compiled=self._graph is not None,
            graph_nodes=self.REGISTERED_NODES,
            litellm_configured=self._settings.has_llm_provider_configured,
            litellm_model=self._settings.litellm_default_model or None,
        )

    def preview_route(self, payload: RoutePreviewRequest) -> RoutePreviewResponse:
        result = self._graph.invoke(
            {
                "utterance": payload.utterance,
                "intent": "general",
                "target_agent": "concierge_agent",
                "trace": [],
            }
        )
        return RoutePreviewResponse(
            session_id=payload.session_id,
            detected_intent=result["intent"],
            target_agent_node=result["target_agent"],
            graph_nodes_executed=result["trace"],
            llm_invoked=False,
            note=(
                "Executed deterministic LangGraph foundation router. "
                "LLM tool execution is deferred until Phase 2 agent implementation."
            ),
        )
