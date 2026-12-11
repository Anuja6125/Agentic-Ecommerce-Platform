# Development Roadmap

This roadmap sequences delivery from the **working foundation (Phase 1)** through an end-to-end **demonstrable MVP (Phases 2–4)** and into **production microservice scaling (Phase 5)**.

---

## Phase 1 — Project Foundation (Completed in Current Milestone)
- Monorepo layout (`frontend/`, `backend/`, `infrastructure/`, `docs/`).
- Next.js 15 + React 19 + strict TypeScript + Tailwind CSS + Shadcn/UI + Zustand + TanStack Query.
- FastAPI modular monolith with all 8 bounded modules, typed `Protocol` interfaces, Pydantic v2 validation, OpenAPI documentation, CORS, structured JSON logging, and centralized error handling.
- LangGraph topology compilation and LiteLLM environment-driven configuration boundary.
- Docker Compose orchestration for `frontend`, `backend`, `postgres` (`pgvector`), and `redis`.
- Health checks (`/api/health`, `/health/live`, `/health/ready`, `/health`) and automated tests.

## Phase 2 — Conversational Discovery & Hybrid Catalog Search
- Add Alembic migrations for `catalog`, `memory`, and `gateway` schemas.
- Ingest a curated Indian multi-merchant demo catalog with real `pgvector` embeddings + PostgreSQL Full-Text Search (RRF ranking).
- Wire LiteLLM calls inside `multi_agent_orchestrator` for natural-language discovery and cross-merchant comparison agents.
- Build the streaming chat and product comparison UI in `frontend/src/features/commerce/`.

## Phase 3 — Universal Cart, Guardrails & Sandbox UPI Checkout
- Persist universal multi-merchant carts and append-only audit logs in the `ledger` schema.
- Enforce deterministic `guardrail_cart_ledger` checks on every agent cart proposal and checkout initiation.
- Connect `commerce_execution_mcp` to sandbox merchant / ONDC-compatible MCP servers for quote verification and order placement.
- Integrate a certified Indian UPI payment gateway **sandbox** (e.g., Razorpay / Cashfree / NPCI sandbox) in `payment_settlement` with signed webhook verification and idempotency enforcement.

## Phase 4 — Indic Voice, Order Tracking & AI Returns/Refunds
- Enable Indic ASR/TTS adapters (Hindi, Hinglish, Tamil, Telugu) in `indic_voice_multimodal`.
- Implement order tracking timelines and automated policy-checked returns/refunds via LangGraph post-order agents.
- Add DPDP user memory consent controls and preference recall in `user_memory`.

## Phase 5 — AWS Mumbai (`ap-south-1`) Hardening & Microservice Extraction
- Provision AWS Mumbai infrastructure via IaC (ECS Fargate, RDS PostgreSQL with `pgvector`, ElastiCache, ALB, WAF, Secrets Manager, CloudWatch).
- Add OpenTelemetry distributed tracing, load testing, and automated CI/CD pipelines.
- Extract high-throughput modules (`hybrid_catalog_search`, `multi_agent_orchestrator`, `payment_settlement`) into independent services using the existing `Protocol` boundaries.
