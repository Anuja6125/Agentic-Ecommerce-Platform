from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.commerce_execution_mcp.schemas import (
    CommerceMcpStatusResponse,
    McpToolContract,
)


class CommerceExecutionMcpProtocol(Protocol):
    """Typed boundary contract for Commerce Execution & MCP Hub."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> CommerceMcpStatusResponse: ...

    def list_tools(self) -> list[McpToolContract]: ...
