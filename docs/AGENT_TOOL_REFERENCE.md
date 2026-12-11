# Agent Tool Reference (MCP-Ready)

All 11 commerce tools are defined independently of any LLM SDK in `backend/app/modules/multi_agent_orchestrator/tools.py`, validated with strict **Pydantic v2** schemas (`extra="forbid"` on inputs), and registered in `MCP_TOOL_REGISTRY` with `.to_mcp_schema()` JSON Schema export for direct Model Context Protocol (MCP) server exposure.

---

## Tool Catalog

| # | Tool Name | Mutating | Auth Guardrail | Database Tables / Repositories | Description |
| --- | --- | --- | --- | --- | --- |
| 1 | `search_catalog` | No | No | `products`, `product_variants`, `product_prices`, `inventory`, `merchants`, `product_categories`, `product_attributes`, `product_images` | Natural-language catalog search with category, brand, size (`UK 9`, `L`), INR min/max price filters, preferred-brand ranking, and live stock filtering (returns top 5). |
| 2 | `compare_products` | No | No | `products`, `product_variants`, `product_prices`, `product_attributes`, `merchants` | Compares 2–3 products by UUIDs or names on best/highest INR price, MRP savings, ratings, GST slab, specs, and generated pros/cons. |
| 3 | `get_user_preferences` | No | No | `UserRepository` (`users`, `user_preferences`) | Retrieves shopper language, currency, shoe/clothing sizes, preferred/excluded brands, categories, and INR budget range. |
| 4 | `save_user_preferences` | Yes | No | `UserRepository.update_preferences` | Merges and persists sizes, preferred brands, categories, and INR budget ceilings in PostgreSQL `user_preferences`. |
| 5 | `get_cart` | No | No | `CartRepository.get_or_create_active_cart` | Retrieves or initializes the shopper's active multi-merchant universal cart with INR subtotal, GST, delivery charges, and totals. |
| 6 | `add_to_cart` | Yes | No | `CartRepository.add_item` | Row-locks cart, validates merchant stock in `inventory`, snapshots INR price from `product_prices`, and recalculates GST & delivery charges. |
| 7 | `remove_from_cart` | Yes | No | `CartRepository.remove_item` | Atomically deletes a cart line item and recalculates universal cart totals. |
| 8 | `update_cart_quantity` | Yes | No | `CartRepository.update_item_quantity` | Validates stock availability, enforces 1–50 quantity cap, and updates line/cart GST & delivery totals atomically. |
| 9 | `get_order_status` | No | No | `OrderRepository` (`orders`, `order_items`, `shipments`) | Lists recent user orders or looks up a specific `order_id` / `order_number`, returning shipment tracking and cancel/return eligibility flags. |
| 10 | `create_return_request` | Yes | **Yes** | `orders`, `returns`, `refund_requests` | Validates cancellation (`CREATED`/`CONFIRMED`/`PROCESSING`) or 7-day return eligibility (`DELIVERED`), creates `Return` + `PENDING` `RefundRequest` (`authorization_required=True`). Never executes a payment refund. |
| 11 | `create_support_ticket` | Yes | No | `support_tickets` | Persists a customer support ticket (`TKT-...`) linked to the shopper and optional order/merchant. |

---

## Tool Invocation Contract

```python
output_dict, duration_ms = await invoke_mcp_tool(
    session=db_session,
    tool_name="search_catalog",
    arguments={
        "query": "running shoes",
        "size": "UK 9",
        "max_price": "2500.00",
        "limit": 5,
    },
)
```

---

## REST API Surface (`/api/v1/agents`)

| Method & Path | Purpose |
| --- | --- |
| `POST /api/v1/agents/chat` | Execute a natural-language multi-agent shopping turn and persist conversation + execution logs. |
| `GET /api/v1/agents/sessions/{session_id}` | Fetch conversation turn history and execution list for a session UUID. |
| `GET /api/v1/agents/executions/{execution_id}` | Inspect execution telemetry, LangGraph steps, token usage, latency, errors, and tool calls. |
| `GET /api/v1/agents/health` | Verify LangGraph compilation, registered agents, all 11 MCP-ready tools, LiteLLM provider config, and DB health. |
| `POST /api/v1/agents/feedback` | Submit 1–5 rating and helpfulness feedback linked to an `execution_id` (persisted to `audit_logs`). |
