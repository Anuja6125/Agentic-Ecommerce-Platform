from __future__ import annotations

from app.core.schemas import ModuleDescriptor
from app.modules.commerce_execution_mcp.schemas import (
    CommerceMcpStatusResponse,
    McpToolContract,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="commerce_execution_mcp",
    name="Commerce Execution & MCP Hub",
    number=6,
    api_prefix="/api/v1/commerce-mcp",
    database_schema="commerce",
    stage="foundation",
    responsibility=(
        "Hosts typed Model Context Protocol (MCP) tool adapters for external merchants, "
        "ONDC Beckn gateways, quote verification, order tracking, and return execution."
    ),
    extraction_target="commerce-mcp-hub-service",
)


class CommerceExecutionMcpService:
    """Registry of typed MCP commerce tool contracts without fake merchant execution."""

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def list_tools(self) -> list[McpToolContract]:
        return [
            McpToolContract(
                tool_name="merchant.verify_quote",
                domain_action="inventory_quote",
                description="Verify live stock, delivery SLA, and INR pricing with a merchant.",
            ),
            McpToolContract(
                tool_name="merchant.create_order",
                domain_action="order_create",
                description="Submit a guardrail-approved universal cart split to a merchant.",
            ),
            McpToolContract(
                tool_name="merchant.track_order",
                domain_action="order_track",
                description="Retrieve fulfillment milestones and shipment tracking events.",
            ),
            McpToolContract(
                tool_name="merchant.initiate_return",
                domain_action="return_initiate",
                description="Initiate policy-checked returns, exchanges, or refund pickups.",
            ),
        ]

    def get_status(self) -> CommerceMcpStatusResponse:
        return CommerceMcpStatusResponse(
            module=MODULE_DESCRIPTOR,
            registered_tools=self.list_tools(),
        )
