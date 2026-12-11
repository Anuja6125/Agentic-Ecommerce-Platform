# AI Agent Architecture

## 1. Overview

The **Multi-Agent AI Orchestration Engine** (`backend/app/modules/multi_agent_orchestrator/`) coordinates six specialized commerce agents on top of **LangGraph `StateGraph`**, **LiteLLM**, and **PostgreSQL 16**.

The engine enforces a strict architectural boundary between **AI reasoning** (intent classification, entity extraction, response synthesis) and **deterministic commerce execution** (Pydantic-validated MCP-ready database tools, inventory checks, GST/delivery math, and refund authorization guardrails).

---

## 2. Six-Agent Topology

| Agent Node | Responsibility | Authorized Tools |
| --- | --- | --- |
| **Supervisor Agent** (`supervisor`) | Loads shopper preferences, classifies intent (`PRODUCT_SEARCH`, `PRODUCT_COMPARISON`, `CART_MANAGEMENT`, `USER_MEMORY`, `CUSTOMER_SUPPORT`, `GENERAL`), extracts entities, and routes via conditional edges. | `get_user_preferences` |
| **Product Discovery Agent** (`product_discovery`) | Queries PostgreSQL products/variants/prices/inventory with natural-language price, category, size, brand, and preference ranking; returns top 5 matches + `ADD_TO_CART` actions. | `search_catalog` |
| **Product Comparison Agent** (`product_comparison`) | Compares 2–3 products across INR prices, merchant offers, ratings, GST, and technical specs, generating structured pros/cons and best-value winner. | `compare_products` |
| **Shopping Cart Agent** (`shopping_cart`) | Retrieves universal multi-merchant cart, adds/removes items, updates quantities, validates inventory, and recalculates INR subtotal, GST, and per-merchant delivery charges. | `get_cart`, `add_to_cart`, `remove_from_cart`, `update_cart_quantity`, `search_catalog` |
| **User Memory Agent** (`user_memory`) | Retrieves and persists shopper sizes (shoe/clothing), preferred brands, categories, and INR budget ceilings in PostgreSQL `user_preferences`. | `get_user_preferences`, `save_user_preferences` |
| **Customer Support Agent** (`customer_support`) | Looks up orders and shipments, validates cancellation and 7-day return eligibility, prepares `PENDING` refund requests (never executing financial payouts), and creates support tickets. | `get_order_status`, `create_return_request`, `create_support_ticket` |

---

## 3. Shared `AgentState`

Defined in `backend/app/modules/multi_agent_orchestrator/graph.py`:
- `user_id`, `session_id`, `language`, `message`
- `conversation_history` (loaded from `conversation_messages` + LangGraph `MemorySaver` checkpointing keyed by `thread_id = session_id`)
- `user_intent`, `extracted_entities`, `user_preferences`
- `retrieved_products`, `comparison`, `cart`
- `selected_agent`, `tool_results`, `actions`
- `response`, `execution_status`, `errors`
- Telemetry: `mode`, `model_provider`, `model_name`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd`, `steps_trace`

---

## 4. LiteLLM Provider Abstraction & Deterministic Demo Mode

Implemented in `backend/app/modules/multi_agent_orchestrator/llm.py`:
- **Environment-driven providers**: Supports **OpenAI** (`OPENAI_API_KEY`), **Gemini** (`GEMINI_API_KEY`), **Qwen / DashScope** (`QWEN_API_KEY`, `QWEN_API_BASE`), and **Anthropic** (`ANTHROPIC_API_KEY`) with `LITELLM_DEFAULT_MODEL` and ordered `LITELLM_FALLBACK_MODELS`.
- **Single-call structured classification**: Avoids redundant LLM calls by returning structured JSON (`intent` + `entities`) in one call, while all database reads/writes execute deterministically in typed Python tools.
- **Provider failure resilience**: Automatically tries configured fallback models; if all providers fail, captures `LLMProviderError` cleanly, logs `status="FAILED"` in `agent_executions`, and returns a structured response with `errors`.
- **Transparent Deterministic Demo Mode**: When no LLM API key is configured, the engine runs a deterministic Indian-commerce NLP parser and explicitly labels every response with `"mode": "deterministic_demo"` and `[Deterministic Demo Mode — no external LLM API key configured]`.

---

## 5. Execution Logging & Observability

Every chat turn persists durably into PostgreSQL:
- `conversation_sessions` & `conversation_messages` (USER + ASSISTANT turns)
- `agent_definitions` (auto-registered per specialized agent)
- `agent_executions` (user, session, agent name, model/provider, token counts, cost, duration, status, errors)
- `agent_execution_steps` (node-by-node LangGraph execution trace)
- `agent_tool_calls` (each MCP-ready tool request, response summary, latency, and status)
- `audit_logs` (quality feedback submitted via `POST /api/v1/agents/feedback`)

---

## 6. Safety & Guardrail Invariants

1. LLMs never execute raw SQL or direct ORM mutations; every action flows through Pydantic-validated tools in `MCP_TOOL_REGISTRY`.
2. Financial payments and refunds are never executed automatically by agents; `create_return_request` only creates a `PENDING` `RefundRequest` flagged `authorization_required: true`.
3. Monetary amounts remain exact `Decimal` (`NUMERIC(12, 2)`) in `INR`.
