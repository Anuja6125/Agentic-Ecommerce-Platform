# Database & Caching Design

## 1. Storage Engine Selection

- **Primary Relational & Vector Store**: PostgreSQL 16 with `pgvector` and `pgcrypto` extensions (`pgvector/pgvector:pg16` locally; Amazon RDS for PostgreSQL in `ap-south-1`).
- **Session & Low-Latency Cache**: Redis 7 (`redis:7-alpine` locally; Amazon ElastiCache in `ap-south-1`).

## 2. Logical Schema Isolation

To preserve microservice extraction boundaries inside the modular monolith, `infrastructure/postgres/init.sql` initializes six module-owned schemas upfront:

| Schema | Owning Module | Planned Tables (Phase 2+) | Vector / Index Strategy |
| --- | --- | --- | --- |
| `gateway` | 1. Omnichannel Gateway | `channel_accounts`, `conversation_turns` | B-tree on `(session_id, created_at)` |
| `memory` | 4. User Memory & Preference | `user_profiles`, `consent_audit`, `preference_memories` | `vector(1536)` with HNSW cosine index (`vector_cosine_ops`) |
| `catalog` | 5. Hybrid Catalog & Search | `merchants`, `canonical_products`, `merchant_offers`, `product_embeddings` | `vector(1536)` HNSW index + `tsvector` GIN index for hybrid RRF |
| `commerce` | 6. Commerce Execution & MCP | `mcp_connectors`, `merchant_orders`, `fulfillment_events`, `return_requests` | Unique `(merchant_id, external_order_id)` |
| `ledger` | 7. Guardrail & Cart Ledger | `universal_carts`, `cart_items`, `guardrail_decisions`, `order_ledger_entries` | Append-only audit entries; `NUMERIC(12, 2)` for INR amounts |
| `payments` | 8. Payment & Settlement | `upi_payment_intents`, `psp_webhook_events`, `merchant_settlements`, `refund_records` | Unique `idempotency_key`; immutable status transitions |

## 3. Data Integrity Rules

- **No cross-schema foreign keys**: Referential links across modules use opaque UUID/string identifiers (`user_id`, `merchant_id`, `cart_id`) validated through module APIs so schemas can be split across independent RDS instances later.
- **Exact Financial Precision**: All INR monetary values use `NUMERIC(12, 2)` in PostgreSQL and `Decimal` in Python — never floating-point types.
- **pgvector Preparation**: The `vector` extension is enabled at database bootstrap and verified live by `/health/ready`.

## 4. Redis Key Namespace & TTL Policy

All Redis keys are prefixed with `REDIS_KEY_PREFIX` (`agentic_commerce` by default):

| Key Pattern | Owner | Purpose | Default TTL |
| --- | --- | --- | --- |
| `agentic_commerce:gateway_session:{session_id}` | Module 1 | Active conversational session envelope | 3600s (sliding) |
| `agentic_commerce:rate_limit:{channel}:{id}` | Module 1 | Per-user/channel sliding-window throttle | 60s |
| `agentic_commerce:catalog_query:{hash}` | Module 5 | Short-lived hybrid search cache | 120s |
| `agentic_commerce:idempotency:{scope}:{key}` | Modules 6–8 | Fast idempotency lock before DB commit | 86400s |

## 5. Migrations Strategy

In Phase 2, Alembic will manage schema migrations with per-module version hygiene (`alembic revision --autogenerate`) targeting the pre-provisioned schemas above.
