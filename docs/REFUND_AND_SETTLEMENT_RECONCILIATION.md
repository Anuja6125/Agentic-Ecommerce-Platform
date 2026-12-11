# Refund Orchestration & Daily Settlement Reconciliation

## Provider-Backed Refunds (`POST /api/v1/payments/upi/{payment_reference}/refunds`)

- **Full & Partial Support**: Validates user ownership (`403 PAYMENT_OWNERSHIP_DENIED`), requires a `CAPTURED` or `PARTIALLY_REFUNDED` payment with a linked order, and prevents total refunds (succeeded + in-flight) from exceeding the captured INR amount (`409 REFUND_EXCEEDS_CAPTURED_AMOUNT`).
- **Step 6 Governance Preserved**: Refunds exceeding ₹5,000 (`refund_auto_approve_limit_inr`) enter `REQUESTED` / `PENDING_HUMAN_APPROVAL` rather than auto-executing.
- **Provider-Confirmed Completion**: Initiated refunds remain in `PROCESSING` until an authenticated `refund.succeeded` or `refund.failed` webhook arrives, at which point `Refund.status` and `Payment.status` (`PARTIALLY_REFUNDED` / `REFUNDED`) are updated deterministically.

## Daily Settlement Import & Exception Engine

`POST /api/v1/payments/settlements/import` persists a `SettlementImportBatch` (idempotent on `report_reference`) and reconciles every row against internal `Payment`, `Order`, and `Refund` records:

| Condition | Outcome |
|---|---|
| `currency != "INR"` | `SettlementException(exception_type="CURRENCY_MISMATCH")` |
| No internal `Payment` matches `provider_payment_id` / `payment_reference` | `SettlementException(exception_type="UNMATCHED")` |
| Payment already settled in batch or in `settlement_records` | `SettlementException(exception_type="DUPLICATE")` |
| `reported_gross < captured_amount - succeeded_refunds` | `SettlementException(exception_type="SHORT_PAID")` |
| `reported_gross > captured_amount - succeeded_refunds` | `SettlementException(exception_type="OVERPAID")` |
| Exact match | Creates `SettlementRecord(status="SETTLED", utr_number=...)` + `PaymentLedgerEvent(SETTLEMENT_MATCHED)` |

Finance operators inspect batches and open exceptions via `GET /api/v1/payments/settlements/batches` and `GET /api/v1/payments/settlements/exceptions`.
