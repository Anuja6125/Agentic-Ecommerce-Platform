# Customer Resolution Agent & Post-Purchase MCP Tools

## 1. LangGraph Integration

The `customer_support` node in `backend/app/modules/multi_agent_orchestrator/graph.py` operates as the **Customer Resolution Agent**, orchestrated by the Supervisor Agent with full PostgreSQL execution telemetry (`agent_executions`, `agent_execution_steps`, `agent_tool_calls`).

Supported user intents routed to `customer_support`:
- Order tracking & shipment ETA (`track`, `where is my order`, `shipment`, `delivery`)
- Order cancellation (`cancel`)
- Return & exchange eligibility and status (`return`, `exchange`, `return status`)
- Refund status & human-approval explanation (`refund`)
- ONDC IGM grievance filing & status (`grievance`, `igm`, `damaged`, `missing item`, `wrong item`, `delayed delivery`)
- Human support escalation (`escalate`, `human support`)
- General support tickets (`support ticket`)

## 2. MCP-Ready Post-Purchase Tools (12 Tools)

Registered in `MCP_TOOL_REGISTRY` (27 total MCP tools across Steps 3, 5, and 6):

1. `get_order_details` — Ownership-verified order & line-item details
2. `track_order` — Multi-merchant shipments and append-only timeline (`simulated: true` disclosed)
3. `check_cancellation_eligibility` — Deterministic full & item-level cancel eligibility
4. `request_order_cancellation` — **Guardrail-protected**: requires `explicit_user_confirmation=True`
5. `check_return_eligibility` — Deterministic return window & product policy check
6. `create_return_request` — Prepares return request with strict authorization notice
7. `get_return_status` — Return/exchange lifecycle & simulated reverse pickup AWB
8. `request_exchange` — **Guardrail-protected**: requires `explicit_user_confirmation=True`, verifies replacement stock, never fabricates a replacement order
9. `get_refund_status` — Deterministic refund status & human-approval visibility
10. `create_grievance` — Opens ONDC IGM-compatible grievance (simulated local network)
11. `get_grievance_status` — Retrieves grievance status, SLA deadlines, and timeline
12. `escalate_to_human_support` — Escalates to `human-resolution-queue` (`URGENT` `SupportTicket`)

## 3. Hard Guardrails

- **No Direct LLM Mutations**: The agent never mutates orders, inventory, payments, refunds, returns, or grievances directly; every action passes through `PostPurchaseService` via validated MCP tools.
- **Explicit Confirmation Before Destructive Actions**: When a shopper asks the chat agent to cancel, return, or exchange an order, the agent checks deterministic eligibility and returns a structured action card (`CONFIRM_CANCELLATION_REQUIRED`, `CONFIRM_RETURN_REQUIRED`, `CONFIRM_EXCHANGE_REQUIRED`) without mutating state until explicit confirmation is provided.
- **Human Approval Above ₹5,000**: Refund payouts above ₹5,000 (or repeat-refund abuse flags) cannot be auto-settled by the agent and remain in `PENDING_HUMAN_APPROVAL` until an authorized human approves via `POST /api/v1/refunds/{refund_id}/approve`.
- **Ownership Verification**: Every tool validates `order.user_id == payload.user_id` and rejects cross-user access with `403`.
- **Zero Fabrication**: The agent never invents live carrier scans, refund UTRs, live ONDC ticket IDs, or replacement orders.
