# Post-Purchase Architecture — Agentic Commerce Platform

## 1. Overview

Step 06 extends the modular monolith with a deterministic post-purchase lifecycle layer covering:

1. **Order Tracking & Multi-Merchant Shipments** (`OrderTrackingEvent`, `Shipment`, `OrderStatusHistory`)
2. **Deterministic Cancellation Engine** (full & item-level cancellation, pessimistic locking, inventory release, strict separation from payment refund settlement)
3. **Returns & Exchanges Engine** (configurable return windows, product-level returnability policies, evidence metadata, reverse pickup lifecycle, replacement variant stock verification)
4. **Deterministic Refund Engine** (`Decimal` INR precision, captured-payment ceiling enforcement, idempotency, HMAC-SHA256 signed webhooks with replay protection, ₹5,000 auto-approval vs human-approval governance, repeat-abuse escalation)
5. **ONDC IGM-Compatible Grievance Workflow** (`GrievanceCase`, `GrievanceEvent`, linked `SupportTicket`, category SLA deadlines, escalation & resolution)
6. **Customer Resolution Agent** (LangGraph `customer_support` node + 12 typed MCP-ready post-purchase tools with hard confirmation & ownership guardrails)
7. **Proactive Notifications** (`NotificationDispatcher` with `dedup_key` uniqueness and DPDP `UserConsent` gating)

## 2. Database Schema Extensions (Migration `44679fde127d`)

All schema changes are additive and backward-compatible with Steps 1–5:

- **New Tables**:
  - `order_tracking_events`: append-only granular timeline covering all 14 lifecycle events with `shipment_id`, `event_source`, `reference_id`, `simulated`, and unique `idempotency_key`.
  - `grievance_cases`: ONDC IGM-compatible grievance cases linked to `users`, `orders`, `shipments`, `merchants`, and `support_tickets`, with `response_due_at`, `resolution_due_at`, `escalated_at`, `resolved_at`, and `simulated`.
  - `grievance_events`: append-only inbound/outbound/internal IGM audit log per grievance.
- **Additive Extensions to Existing Tables**:
  - `orders`: `cancel_idempotency_key` (UNIQUE)
  - `returns`: `return_type` (`RETURN` | `EXCHANGE`), `quantity`, `replacement_variant_id`, `replacement_order_id`, `refund_amount`, `evidence_json`, `idempotency_key` (UNIQUE), `approved_by`, `rejection_reason`
  - `refunds`: expanded status constraint (`REQUESTED`, `APPROVED`, `INITIATED`, `PROCESSING`, `SUCCEEDED`, `FAILED`, `REJECTED`), `return_id`, `cancellation_reference`, `requires_human_approval`, `approval_status`, `approved_by`, `approved_at`, `escalation_reason`
  - `notifications`: `dedup_key` (UNIQUE), `simulated`, `metadata_json`

## 3. Provider-Independent Adapters & Local Simulators

External carrier, reverse-logistics, ONDC IGM, refund settlement, and WhatsApp dependencies are isolated behind Python `Protocol` interfaces in `backend/app/modules/post_purchase/adapters.py`:

| Interface | Local Simulator Implementation | Explicit Disclosure |
|---|---|---|
| `ShipmentTrackingAdapter` | `LocalTrackingSimulator` | `simulated: true` + carrier disclaimer |
| `ReversePickupAdapter` | `LocalReversePickupSimulator` | `simulated: true` + `SIMREV-*` AWB |
| `OndcIgmAdapter` | `LocalOndcIgmSimulator` | `simulated: true` + `SIM-IGM-*` ID; Beckn payload isolated inside adapter |
| `RefundGatewayAdapter` | `LocalSandboxRefundAdapter` | `simulated: true` + HMAC-SHA256 webhook verification |
| `WhatsAppNotificationAdapter` | `LocalNotificationSimulator` | `simulated: true` + DPDP consent check |

Simulated data is never represented as a live carrier, bank payout, WhatsApp delivery, or live ONDC network submission.

## 4. Checkout Integration Hook

When Step 5's `CheckoutExecutionService.process_sandbox_webhook` captures a sandbox payment (`payment.captured`) and creates an `Order`, it invokes `PostPurchaseService.initialize_order_post_purchase(session, order)`:

- Provisions one `Shipment` per distinct merchant in the order with simulated AWB and `estimated_delivery_at`.
- Records the initial `ORDER_CONFIRMED` row in `order_tracking_events`.
- Dispatches a deduplicated `ORDER_CONFIRMED` notification (in-app + consent-gated simulated WhatsApp).
