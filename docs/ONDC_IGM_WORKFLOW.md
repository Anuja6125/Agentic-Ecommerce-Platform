# ONDC IGM-Compatible Grievance Workflow

## 1. Purpose & Simulation Disclosure

This platform implements an **ONDC Issue & Grievance Management (IGM) compatible** workflow using a provider-independent adapter (`OndcIgmAdapter`) backed locally by `LocalOndcIgmSimulator`.

- All protocol-specific Beckn IGM fields (`context`, `message.issue`, `sub_category` codes such as `FLM02`, `ITM03`, `PMT02`) are isolated inside `LocalOndcIgmSimulator`.
- Every grievance case and event explicitly sets `simulated: true` and returns a clear disclaimer stating that no live ONDC network node transmission occurred.

## 2. Categories & Configurable SLA Deadlines

| Category | ONDC Sub-Category Code (Simulated) | Response SLA | Resolution SLA |
|---|---|---|---|
| `DELAYED_DELIVERY` | `FLM02` | 12 hours | 48 hours |
| `DAMAGED_PRODUCT` | `ITM03` | 24 hours | 72 hours |
| `MISSING_ITEM` | `ITM01` | 24 hours | 72 hours |
| `INCORRECT_PRODUCT` | `ITM04` | 24 hours | 72 hours |
| `REFUND_DELAY` | `PMT02` | 12 hours | 48 hours |
| `SELLER_DISPUTE` | `ORD03` | 24 hours | 96 hours |
| `OTHER` | `ORD01` | 24 hours | 96 hours |

## 3. State Lifecycle

Supported statuses: `OPEN`, `ACKNOWLEDGED`, `IN_PROGRESS`, `ESCALATED`, `RESOLVED`, `CLOSED`.

- Opening a grievance automatically creates a synchronized `SupportTicket` (`TKT-IGM-...`) linked via `grievance_cases.support_ticket_id`, records an outbound `ISSUE_OPENED` `GrievanceEvent` containing the Beckn-structured payload, writes an `AuditLog`, and dispatches a `GRIEVANCE_STATUS_CHANGED` notification.
- Escalation (`POST /api/v1/igm/issues/{issue_id}/escalate`) transitions the case to `ESCALATED`, sets `escalated_at`, elevates the linked `SupportTicket` priority to `URGENT`, and records an outbound `ISSUE_ESCALATED` event (`ODR_GRO_SIMULATED`).
- Resolution (`POST /api/v1/igm/issues/{issue_id}/resolve`) transitions to `RESOLVED` (or `CLOSED` when `close_immediately: true`), records `resolution_summary`, and updates the linked `SupportTicket`.

## 4. API Endpoints

- `POST /api/v1/igm/issues` — Open a grievance case
- `GET /api/v1/igm/issues` — List grievances filtered by `user_id`, `order_id`, or `status`
- `GET /api/v1/igm/issues/{issue_id}` — Retrieve grievance details and append-only event timeline
- `POST /api/v1/igm/issues/{issue_id}/events` — Record inbound seller or internal updates
- `POST /api/v1/igm/issues/{issue_id}/escalate` — Escalate to GRO/ODR desk
- `POST /api/v1/igm/issues/{issue_id}/resolve` — Resolve or close the issue
