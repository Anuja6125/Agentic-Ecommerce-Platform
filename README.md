# Autonomous Agentic Commerce Platform (India) — MVP Foundation

A scalable **modular monolith** foundation for an AI-powered conversational commerce platform built for India (natural language discovery, cross-merchant comparison, universal cart, UPI checkout, order tracking, and AI-assisted returns/refunds), targeting **AWS Mumbai (`ap-south-1`)**.

## Technology Stack

- **Frontend**: Next.js 15+, React 19, TypeScript (strict), Tailwind CSS, Shadcn/UI, Zustand, TanStack Query, Vitest
- **Backend**: Python 3.12+, FastAPI, Pydantic v2, LangGraph, LiteLLM, SQLAlchemy (async), `asyncpg`, `pgvector`, Redis (`redis.asyncio`), Pytest
- **Data & Infra**: PostgreSQL 16 + `pgvector`, Redis 7, Docker & Docker Compose, AWS Mumbai (`ap-south-1`) target

## Eight Modular Monolith Domains

| # | Module | API Prefix | DB Schema |
| --- | --- | --- | --- |
| 1 | Omnichannel Gateway & Session | `/api/v1/gateway` | `gateway` (+ Redis) |
| 2 | Indic Voice & Multimodal Pipeline | `/api/v1/multimodal` | stateless |
| 3 | Multi-Agent Orchestrator (LangGraph + LiteLLM) | `/api/v1/orchestrator` | stateless |
| 4 | User Memory & Preference Engine | `/api/v1/memory` | `memory` (`pgvector`) |
| 5 | Hybrid Catalog & Search Engine | `/api/v1/catalog` | `catalog` (`pgvector`) |
| 6 | Commerce Execution & MCP Hub | `/api/v1/commerce-mcp` | `commerce` |
| 7 | Deterministic Guardrail & Cart Ledger | `/api/v1/cart-ledger` | `ledger` |
| 8 | Payment & Settlement Engine (UPI) | `/api/v1/payments` | `payments` |

## Prerequisites

- **Docker Desktop** (for PostgreSQL `pgvector`, Redis, or full-stack containerized runs)
- **Python 3.12+** (for local backend runs)
- **Node.js 22+ & npm** (for local frontend runs)

## Quick Start

### 1. One-Command Local Demo (Windows PowerShell)

```powershell
# Starts Postgres (pgvector) & Redis, runs Alembic migrations + repeatable demo seed,
# builds Next.js if needed, and launches FastAPI (:8000) + Next.js (:3000):
.\scripts\start-demo.ps1 -KeepAlive

# Stop demo servers (add -StopInfra to also stop Postgres & Redis):
.\scripts\stop-demo.ps1

# Reset & re-seed demo data:
.\scripts\reset-demo.ps1
```

See [docs/DEMO_RUNBOOK.md](docs/DEMO_RUNBOOK.md) for the full stakeholder walkthrough and [docs/RELEASE_READINESS.md](docs/RELEASE_READINESS.md) for test and dependency audit status.

### 2. Configure Environment Variables

```bash
cp .env.example .env
```

Adjust credentials in `.env` as needed. Never commit `.env` or real API keys to Git.

### 2. Run Full Stack via Docker Compose

```bash
docker compose up --build
```

Services:
- Frontend UI: http://localhost:3000 (Health: http://localhost:3000/api/health)
- Backend API: http://localhost:8000 (OpenAPI Swagger: http://localhost:8000/docs, ReDoc: http://localhost:8000/redoc)
- Backend Health: http://localhost:8000/health | `/health/live` | `/health/ready`
- PostgreSQL (`pgvector`): `localhost:5432`
- Redis: `localhost:6379`

### 3. Run Locally for Development

Start backing infrastructure (PostgreSQL + Redis):

```bash
docker compose up -d postgres redis
```

Run Backend (PowerShell):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
.\.venv\Scripts\uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Run Frontend (PowerShell):

```powershell
cd frontend
npm install
npm run dev
```

## Running Automated Tests

Backend unit tests:

```powershell
cd backend
.\.venv\Scripts\pytest -v
```

Backend infrastructure connectivity tests (with PostgreSQL & Redis running):

```powershell
cd backend
$env:RUN_INFRA_TESTS="1"
.\.venv\Scripts\pytest -v
```

Frontend typecheck and unit tests:

```powershell
cd frontend
npm run typecheck
npm test
```

## Documentation

- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Module Breakdown](docs/MODULE_BREAKDOWN.md)
- [API Design](docs/API_DESIGN.md)
- [Database & Caching Design](docs/DATABASE_DESIGN.md)
- [Development Roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [AWS Mumbai Deployment Target](infrastructure/aws/README.md)
