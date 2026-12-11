# System Architecture

## 1. Architectural Strategy

The India Autonomous Agentic Commerce Platform adopts a **Modular Monolith** for the MVP demonstration phase, with explicit structural discipline so any of its eight domain modules can be extracted into independently deployable microservices on **AWS Mumbai (`ap-south-1`)** as traffic, team ownership, or compliance isolation demands grow.

### Why Modular Monolith First?
- **Fast iteration for MVP**: Single backend deployment artifact, unified OpenAPI specification, atomic local debugging, and zero distributed network overhead during early development.
- **Microservice-ready boundaries**: Each module owns its directory, Pydantic v2 DTOs (`schemas.py`), typed `Protocol` contract (`interfaces.py`), isolated business logic (`service.py`), versioned FastAPI router (`router.py`), and dedicated PostgreSQL schema.
- **No cross-module table joins**: Modules interact strictly through injected `Protocol` interfaces wired in `backend/app/core/container.py`.

## 2. High-Level Topology

```mermaid
flowchart TB
  User["Indian Consumer (Web / Mobile Web / Future WhatsApp & Voice)"]
  FE["Next.js 15 + React 19 Frontend\n(Tailwind, Shadcn/UI, Zustand, TanStack Query)"]

  subgraph BE["FastAPI Modular Monolith (Python 3.12, Pydantic v2)"]
    M1["1. Omnichannel Gateway & Session"]
    M2["2. Indic Voice & Multimodal Pipeline"]
    M3["3. Multi-Agent Orchestrator\n(LangGraph + LiteLLM)"]
    M4["4. User Memory & Preference Engine"]
    M5["5. Hybrid Catalog & Search Engine"]
    M6["6. Commerce Execution & MCP Hub"]
    M7["7. Deterministic Guardrail & Cart Ledger"]
    M8["8. Payment & Settlement Engine (UPI)"]
  end

  PG[("PostgreSQL 16 + pgvector\nSchemas: gateway, memory, catalog,\ncommerce, ledger, payments")]
  RD[("Redis 7\nSessions, Cache, Rate Limits")]
  EXT["Future External Systems\n(LLM APIs via LiteLLM, ONDC/Merchant MCP,\nUPI PSP Sandbox/Production)"]

  User --> FE
  FE --> M1
  M1 --> M2
  M2 --> M3
  M3 --> M4
  M3 --> M5
  M3 --> M6
  M3 --> M7
  M7 --> M8
  M1 --> RD
  M4 --> PG
  M5 --> PG
  M6 --> PG
  M7 --> PG
  M8 --> PG
  M3 -. "Phase 2+" .-> EXT
  M6 -. "Phase 2+" .-> EXT
  M8 -. "Phase 3+" .-> EXT
```

## 3. Core Architectural Invariants

1. **Deterministic Safety Boundary**: LLMs (`multi_agent_orchestrator`) may propose intents, queries, and cart actions, but **never** directly mutate financial ledgers or trigger UPI transactions. Every cart/checkout mutation passes through deterministic validation in `guardrail_cart_ledger` (INR currency checks, quantity caps, user budget ceiling, NPCI ₹1,00,000 standard UPI transaction limit) before reaching `payment_settlement`.
2. **Idempotent Commerce & Payment Execution**: All order submissions and UPI payment intents require caller-supplied idempotency keys to protect against retries across flaky mobile networks.
3. **India Data Residency & Compliance**:
   - Target AWS region is **Mumbai (`ap-south-1`)** to align with RBI payment data localization guidelines and India's Digital Personal Data Protection (DPDP) Act 2023.
   - User memory (`user_memory`) models explicit DPDP personalization consent flags.
4. **Honest Integration Boundaries**: External integrations (LLM keys, merchant MCP adapters, UPI PSP gateways) default to explicit `unconfigured` / `sandbox_not_configured` status until credentials and adapters are wired in later phases.

## 4. AWS Mumbai (`ap-south-1`) Deployment Target

| Layer | Local Development | AWS Mumbai (`ap-south-1`) Target |
| --- | --- | --- |
| Ingress & TLS | Direct localhost ports (`3000`, `8000`) | CloudFront + AWS WAF + ALB (ACM TLS) |
| Frontend | Next.js dev/standalone container | ECS Fargate service (`frontend`) |
| Backend | FastAPI Uvicorn container | ECS Fargate service (`backend`) |
| Relational + Vector DB | Docker `pgvector/pgvector:pg16` | Amazon RDS for PostgreSQL 16 + `pgvector` |
| Session & Cache | Docker `redis:7-alpine` | Amazon ElastiCache (Redis/Valkey 7) |
| Secrets | Local `.env` (gitignored) | AWS Secrets Manager + SSM Parameter Store |
| Observability | Structured JSON stdout logs | CloudWatch Logs + OpenTelemetry / X-Ray |

## 5. Microservice Extraction Blueprint

When a module becomes a scaling or compliance bottleneck, extract it in three steps without modifying frontend clients:
1. Promote the module package (`backend/app/modules/<name>`) to a standalone FastAPI service using its existing `router.py`, `service.py`, and `schemas.py`.
2. Migrate its isolated PostgreSQL schema (`gateway`, `memory`, `catalog`, `commerce`, `ledger`, or `payments`) to a dedicated RDS instance if required.
3. Replace the in-process implementation in `backend/app/core/container.py` with an async `httpx` or gRPC adapter implementing the exact same `Protocol` from `interfaces.py`.
