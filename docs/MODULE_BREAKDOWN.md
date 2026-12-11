# Module Breakdown

The backend is organized into **eight logically independent modules** under `backend/app/modules/`. Every module enforces a strict four-file contract:

- `schemas.py` — Strictly typed Pydantic v2 request/response DTOs (`extra="forbid"` on write requests).
- `interfaces.py` — `typing.Protocol` defining the module's public boundary for cross-module calls.
- `service.py` — Independent domain logic with zero direct imports from sibling modules' internals.
- `router.py` — Versioned FastAPI `APIRouter` mounted under `/api/v1/<prefix>`.

---

## 1. Omnichannel Gateway & Session (`omnichannel_gateway`)
- **API Prefix**: `/api/v1/gateway`
- **PostgreSQL Schema**: `gateway` | **Redis Namespace**: `agentic_commerce:gateway_session:*`
- **Responsibility**: Terminates Web, Mobile Web, and future WhatsApp/Voice channels; provisions and retrieves Redis-backed conversational session envelopes with TTL management; enforces ingress correlation IDs and future rate limiting.
- **Future Microservice Target**: `gateway-edge-service`

## 2. Indic Voice & Multimodal Pipeline (`indic_voice_multimodal`)
- **API Prefix**: `/api/v1/multimodal`
- **PostgreSQL Schema**: Stateless (media artifacts stored in S3 in later phases)
- **Responsibility**: Detects Indic scripts (Latin, Devanagari, Tamil, Hinglish/mixed), normalizes noisy user utterances, infers Indian locales (`en-IN`, `hi-IN`, `ta-IN`, `te-IN`, `bn-IN`, `mr-IN`, `kn-IN`), and defines contracts for future ASR/TTS and visual product search preprocessing.
- **Future Microservice Target**: `indic-multimodal-service`

## 3. Multi-Agent Orchestrator (`multi_agent_orchestrator`)
- **API Prefix**: `/api/v1/orchestrator`
- **PostgreSQL Schema**: Stateless (LangGraph checkpointer backed by PostgreSQL in Phase 2)
- **Responsibility**: Compiles and executes the LangGraph state graph routing consumer utterances across specialized commerce agent nodes (`discovery_agent`, `comparison_agent`, `cart_guardrail_agent`, `checkout_agent`, `order_tracking_agent`, `returns_agent`) and manages the LiteLLM model gateway configuration.
- **Future Microservice Target**: `agent-orchestrator-service`

## 4. User Memory & Preference Engine (`user_memory`)
- **API Prefix**: `/api/v1/memory`
- **PostgreSQL Schema**: `memory` (with `pgvector` 1536-dim embeddings)
- **Responsibility**: Manages long-term shopper preferences (locale, preferred brands, sizing, INR budget ceilings) under India DPDP Act 2023 consent semantics and semantic memory retrieval.
- **Future Microservice Target**: `user-memory-service`

## 5. Hybrid Catalog & Search Engine (`hybrid_catalog_search`)
- **API Prefix**: `/api/v1/catalog`
- **PostgreSQL Schema**: `catalog` (with `pgvector` + PostgreSQL Full-Text Search)
- **Responsibility**: Normalizes multi-merchant product catalogs, plans and executes hybrid semantic (`pgvector`) + lexical (BM25/FTS) Reciprocal Rank Fusion (RRF) search queries, and ranks cross-merchant offers in INR.
- **Future Microservice Target**: `catalog-search-service`

## 6. Commerce Execution & MCP Hub (`commerce_execution_mcp`)
- **API Prefix**: `/api/v1/commerce-mcp`
- **PostgreSQL Schema**: `commerce`
- **Responsibility**: Hosts Model Context Protocol (MCP) tool contracts (`merchant.verify_quote`, `merchant.create_order`, `merchant.track_order`, `merchant.initiate_return`) that decouple AI agents from merchant-specific APIs and ONDC Beckn protocols.
- **Future Microservice Target**: `commerce-mcp-hub-service`

## 7. Deterministic Guardrail & Cart Ledger (`guardrail_cart_ledger`)
- **API Prefix**: `/api/v1/cart-ledger`
- **PostgreSQL Schema**: `ledger`
- **Responsibility**: Non-LLM deterministic validation engine enforcing INR-only pricing, per-SKU quantity caps, user budget ceilings, and UPI single-order transaction limits (`₹1,00,000`), alongside the universal multi-merchant cart state machine and immutable audit ledger.
- **Future Microservice Target**: `cart-guardrail-ledger-service`

## 8. Payment & Settlement Engine (`payment_settlement`)
- **API Prefix**: `/api/v1/payments`
- **PostgreSQL Schema**: `payments`
- **Responsibility**: Owns UPI VPA validation, idempotent UPI Intent/Collect/Autopay initiation contracts, signed PSP webhook verification, multi-merchant split-settlement ledgers, and refund execution records within `ap-south-1`.
- **Future Microservice Target**: `payment-settlement-service`
