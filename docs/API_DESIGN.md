# API Design

## 1. Conventions

- **Base URL (local)**: `http://localhost:8000`
- **Interactive OpenAPI Docs**: `/docs` (Swagger UI), `/redoc` (ReDoc), `/openapi.json` (OpenAPI 3.1 schema)
- **Versioning**: Domain APIs are namespaced under `/api/v1/<module>`.
- **Correlation Tracing**: Every response returns `X-Request-ID` (propagated if provided by the client, otherwise generated as UUIDv4) and correlates with structured JSON logs.
- **Validation**: Strict Pydantic v2 validation (`extra="forbid"` on request DTOs) returning `422 Unprocessable Entity` with structured error payloads.
- **Currency & Locale Defaults**: `INR` (`Decimal` serialized cleanly to preserve paisa precision) and `en-IN` / Indic BCP-47 locale tags.

## 2. Standard Error Envelope

All error responses (`4xx`, `5xx`) conform to `ErrorResponse`:

```json
{
  "error_code": "VALIDATION_ERROR",
  "message": "Request payload validation failed.",
  "request_id": "2f1c7e0a-7c4a-4c36-b62b-9d2a1b4a09e1",
  "details": [],
  "timestamp": "2026-12-08T10:00:00Z"
}
```

## 3. Health & Diagnostics Endpoints

| Service | Method & Path | Purpose | Success Code |
| --- | --- | --- | --- |
| Frontend | `GET /api/health` | Frontend container & Next.js readiness | `200` |
| Backend | `GET /health/live` | Lightweight process liveness probe | `200` |
| Backend | `GET /health/ready` | Verifies live PostgreSQL (`pgvector` + schemas) and Redis `PING` | `200` (`503` if degraded/unhealthy) |
| Backend | `GET /health` | Aggregated dependency status + registry of all 8 modules | `200` |

## 4. Foundation Module Endpoints (`/api/v1`)

| Module | Endpoint | Description |
| --- | --- | --- |
| 1. Gateway | `GET /api/v1/gateway/status` | Supported channels and Redis session TTL configuration |
| 1. Gateway | `POST /api/v1/gateway/sessions` | Creates a Redis-backed session envelope (`201 Created`) |
| 1. Gateway | `GET /api/v1/gateway/sessions/{session_id}` | Retrieves an active session from Redis (`404` if expired/missing) |
| 2. Multimodal | `GET /api/v1/multimodal/status` | Supported Indic locales and modality readiness |
| 2. Multimodal | `POST /api/v1/multimodal/normalize` | Script detection & text normalization for Indic/Hinglish queries |
| 3. Orchestrator | `GET /api/v1/orchestrator/status` | LangGraph compile status, agent nodes, LiteLLM provider config state |
| 3. Orchestrator | `POST /api/v1/orchestrator/route-preview` | Runs the compiled LangGraph intent router without external LLM calls |
| 4. User Memory | `GET /api/v1/memory/status` | `pgvector` embedding dimension and DPDP compliance metadata |
| 4. User Memory | `POST /api/v1/memory/preferences/validate` | Validates shopper preference profiles and INR budget ceilings |
| 5. Catalog Search | `GET /api/v1/catalog/status` | Hybrid search strategy (`hybrid_pgvector_fts_rrf`) and index status |
| 5. Catalog Search | `POST /api/v1/catalog/search/plan` | Builds a typed hybrid dense+lexical query plan |
| 6. Commerce MCP | `GET /api/v1/commerce-mcp/status` | MCP protocol version and live merchant connection count |
| 6. Commerce MCP | `GET /api/v1/commerce-mcp/tools` | Lists typed MCP tool contracts (`unconfigured` in foundation) |
| 7. Cart Ledger | `GET /api/v1/cart-ledger/status` | Active deterministic guardrail rules and caps |
| 7. Cart Ledger | `POST /api/v1/cart-ledger/guardrails/evaluate` | Deterministically approves or rejects a proposed multi-merchant cart mutation |
| 8. Payments | `GET /api/v1/payments/status` | Supported UPI flows, `ap-south-1` residency, PSP sandbox status |
| 8. Payments | `POST /api/v1/payments/upi/validate-vpa` | Deterministic UPI VPA syntax and idempotency key validation |

## 5. Hybrid Catalog, Search & Multi-Agent APIs (Steps 3–4)

| Module | Endpoint | Description |
| --- | --- | --- |
| 3. Agents | `POST /api/v1/agents/chat` | Supervisor-routed LangGraph multi-agent shopping chat |
| 3. Agents | `GET /api/v1/agents/sessions/{session_id}` | Conversation messages & execution history |
| 3. Agents | `GET /api/v1/agents/executions/{execution_id}` | Execution trace, steps, tool calls, and token usage |
| 3. Agents | `GET /api/v1/agents/health` | LangGraph, LiteLLM provider config, and MCP tool health |
| 3. Agents | `POST /api/v1/agents/feedback` | Record shopper quality rating for an execution |
| 5. Catalog Search | `GET /api/v1/catalog/search` | Hybrid PostgreSQL FTS + `pgvector` + optional Typesense search with filters, facets, sorting, and explainable relevance signals |
| 5. Catalog Search | `GET /api/v1/catalog/products/{product_id}` | Detailed product intelligence with normalized comparison attributes and multi-merchant offers |
| 5. Catalog Search | `GET /api/v1/catalog/categories` | Active product categories with live product counts |
| 5. Catalog Search | `POST /api/v1/catalog/import` | Transactional CSV catalog import (multipart file or JSON) with normalization and embedding caching |
| 5. Catalog Search | `GET /api/v1/catalog/import/{job_id}` | Ingestion job status, upsert/embedding counts, and row-level error report |

## 6. Planned Future APIs

- `POST /api/v1/gateway/chat/stream` (SSE / WebSocket streaming conversation endpoint)
- `POST /api/v1/payments/upi/intents` and `POST /api/v1/payments/webhooks/{psp}`
- `GET /api/v1/commerce-mcp/orders/{order_id}/tracking` and `POST /api/v1/commerce-mcp/returns`
