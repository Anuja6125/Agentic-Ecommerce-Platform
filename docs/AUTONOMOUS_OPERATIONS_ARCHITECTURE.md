# Autonomous Operations Architecture

## 1. Overview

Step 07 introduces the **Autonomous Backend Operations Layer** built additively atop Steps 1–6. Four bounded domain agents run through a shared operational framework backed by PostgreSQL, Redis, FastAPI, LangGraph, and the Next.js Governance Dashboard:

1. **Self-Healing SRE & DevOps Agent** (`sre_devops_agent`)
2. **AI Catalog & Merchant Onboarding Agent** (`catalog_merchant_onboarding_agent`)
3. **Growth & Margin Optimization Agent** (`growth_margin_agent`)
4. **Finance & Fraud Sentinel** (`finance_fraud_sentinel`)

## 2. Shared Autonomous Operations Framework

Implemented in `backend/app/modules/autonomous_ops/framework.py`:

- **Agent Registry**: Idempotently registers all four agents in `agent_definitions` (`agent_type='OPERATIONS'`) with schedules, allowed tool lists, and per-agent pause switches (`is_paused`, `paused_reason`).
- **Control Plane**: `operations_controls` stores the global autonomous operations kill switch (`global_kill_switch`), disabled optional integrations, and fallback provider overrides.
- **Execution Engine**: `execute_ops_agent(...)` persists every run to `agent_executions`, `agent_execution_steps`, and `agent_tool_calls` with:
  - `trigger_type` (`MANUAL | SCHEDULED | EVENT`) and `trigger_reference`
  - `idempotency_key` deduplication (scheduled/event replays return `idempotency_replayed=True`)
  - Bounded exponential backoff retries (`ops_max_retries`) for `TransientOpsError`
  - Timeout enforcement (`ops_execution_timeout_seconds`)
  - Failure classification (`TRANSIENT | PERMANENT | TIMEOUT`) and dead-letter handling (`dead_lettered=True` + `SystemEvent` outbox entry)
  - Proposed vs executed action logs, estimated INR financial impact, human-approval flag, and `simulated` flag
- **Single-Hop LangGraph Topology**: `AutonomousOpsLangGraph` (`backend/app/modules/autonomous_ops/ops_graph.py`) gives each operations agent a dedicated LangGraph node with `max_hops = 1`, preventing uncontrolled agent-to-agent loops.
- **Read-Only Ops MCP Tools**: 8 read/inspect MCP tools (`ops_*`) are registered in `MCP_TOOL_REGISTRY` (35 tools total). Destructive infrastructure or financial mutations are never exposed directly to an LLM.

## 3. Additive Database Schema (Migration `abca180f01c9`)

New tables:
- `operations_controls`
- `operations_approvals`
- `operations_incidents`
- `operations_remediation_actions`
- `merchant_onboarding_jobs`
- `catalog_quality_reports`
- `growth_campaigns` & `growth_campaign_events`
- `finance_reconciliation_batches` & `finance_reconciliation_items`
- `fraud_risk_findings`

Additive columns on existing tables:
- `agent_definitions`: `is_paused`, `paused_reason`
- `agent_executions`: `trigger_type`, `trigger_reference`, `idempotency_key`, `actions_proposed_json`, `actions_executed_json`, `estimated_financial_impact_inr`, `requires_human_approval`, `simulated`, `retry_count`, `failure_class`, `dead_lettered`
