from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.schemas import ModuleDescriptor


class McpToolContract(BaseModel):
    tool_name: str
    domain_action: Literal["inventory_quote", "order_create", "order_track", "return_initiate"]
    adapter_status: Literal["unconfigured"] = "unconfigured"
    description: str


class CommerceMcpStatusResponse(BaseModel):
    module: ModuleDescriptor
    protocol_version: str = Field(default="mcp-2025-03")
    registered_tools: list[McpToolContract]
    live_merchants_connected: int = 0
