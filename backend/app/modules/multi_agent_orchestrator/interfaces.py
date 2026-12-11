from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.multi_agent_orchestrator.schemas import (
    OrchestratorStatusResponse,
    RoutePreviewRequest,
    RoutePreviewResponse,
)


class MultiAgentOrchestratorProtocol(Protocol):
    """Typed boundary contract for Multi-Agent Orchestrator."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> OrchestratorStatusResponse: ...

    def preview_route(self, payload: RoutePreviewRequest) -> RoutePreviewResponse: ...
