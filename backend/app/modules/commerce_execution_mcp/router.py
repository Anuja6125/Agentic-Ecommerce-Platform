from __future__ import annotations

from fastapi import APIRouter, Request

from app.modules.commerce_execution_mcp.schemas import (
    CommerceMcpStatusResponse,
    McpToolContract,
)

router = APIRouter(prefix="/commerce-mcp", tags=["6. Commerce Execution & MCP Hub"])


@router.get("/status", response_model=CommerceMcpStatusResponse, summary="MCP hub module status")
async def commerce_mcp_status(request: Request) -> CommerceMcpStatusResponse:
    return request.app.state.container.commerce_execution_mcp.get_status()


@router.get(
    "/tools",
    response_model=list[McpToolContract],
    summary="List registered commerce MCP tool contracts",
)
async def list_mcp_tools(request: Request) -> list[McpToolContract]:
    return request.app.state.container.commerce_execution_mcp.list_tools()
