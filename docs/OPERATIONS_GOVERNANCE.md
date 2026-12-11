# Operations Governance, RBAC & Kill Switches

## 1. Authentication & Role-Based Authorization

Every `/api/v1/ops/*` endpoint requires operator authentication via `X-Ops-API-Key` (`401 OPS_AUTH_REQUIRED` if missing or invalid) and enforces RBAC via `X-Ops-Role`:

| Role | Permitted Capabilities |
|---|---|
| `OPS_ADMIN` | Full read/write access across SRE, Catalog, Growth, Finance, Approvals, and Kill Switches |
| `SRE_ENGINEER` | SRE failure simulation, incidents ack/resolve/remediate, per-agent & global kill switches, approvals |
| `CATALOG_OPS` | Merchant onboarding, catalog quality analysis, catalog approvals |
| `GROWTH_OPS` | Campaign recommendation, approval, activation, growth approvals |
| `FINANCE_OPS` | Reconciliation runs, `RISK_FLAGGED` review, finance approvals |
| `OPS_VIEWER` | Read-only access to overview, incidents, reports, insights, reconciliation, risk findings, approvals (`403` on mutations) |

## 2. Human-in-the-Loop Approvals & Kill Switches

- Unified approval queue (`/api/v1/ops/approvals`) governs SRE high-impact/destructive remediations, failed merchant onboarding reviews, catalog compliance queues, and growth campaign approvals.
- Approving or rejecting an item atomically updates the linked resource and appends an immutable `AuditLog` record.
- **Per-Agent Kill Switch**: `POST /api/v1/ops/agents/{agent_id}/pause` & `/resume`.
- **Global Kill Switch**: `POST /api/v1/ops/kill-switch` blocks all autonomous operations agent runs and remediations with `423 GLOBAL_KILL_SWITCH_ACTIVE`.

## 3. Governance Dashboard & Simulator Limitations

- Accessible at `/ops` in the Next.js application ([ops/page.tsx](file:///c:/Users/ranea/.gemini/antigravity/scratch/agentic-commerce/frontend/src/app/ops/page.tsx)).
- Displays clear simulation notices for local failure injection, simulated campaign delivery, and non-live settlement/ONDC adapters.
- In production, replace static `X-Ops-API-Key` / `X-Ops-Role` headers with verified JWT/OIDC claims from Cognito/SSO and wire cron triggers to AWS EventBridge Scheduler.
