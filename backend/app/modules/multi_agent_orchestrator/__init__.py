"""Module 3: Multi-Agent Orchestrator (LangGraph + LiteLLM boundary)."""

from app.modules.multi_agent_orchestrator.interfaces import MultiAgentOrchestratorProtocol
from app.modules.multi_agent_orchestrator.router import router
from app.modules.multi_agent_orchestrator.service import (
    MODULE_DESCRIPTOR,
    MultiAgentOrchestratorService,
)

__all__ = [
    "MODULE_DESCRIPTOR",
    "MultiAgentOrchestratorProtocol",
    "MultiAgentOrchestratorService",
    "router",
]
