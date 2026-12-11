# Finance & Fraud Sentinel

## 1. Deterministic Financial Reconciliation

Endpoints:
- `POST /api/v1/ops/finance/reconciliation/run`
- `GET /api/v1/ops/finance/reconciliation`
- `GET /api/v1/ops/finance/reconciliation/{batch_id}`

Reconciles real PostgreSQL records without modifying captured payments or fabricating settlement records:
1. Paid/confirmed `orders` vs captured `payments` (`MATCHED`, `UNMATCHED`, or `DISCREPANCY`).
2. Orphan captured `payments` without matching orders (`UNMATCHED`).
3. Succeeded `refunds` sum vs captured `payment.amount` ceiling.
4. `refund_requests` vs executed `refunds`.
5. `settlement_records` counted strictly from persisted records (never invented).
6. Duplicate/ignored or failed `payment_webhooks` (`DUPLICATE` / `UNMATCHED`).

## 2. Explainable Deterministic Risk Rules (`RISK_FLAGGED`)

Endpoints:
- `GET /api/v1/ops/finance/risk-findings`
- `POST /api/v1/ops/finance/risk-findings/{finding_id}/review`

Every finding uses neutral label `RISK_FLAGGED` (never accusing a customer or merchant of fraud) and requires human investigation (`PENDING_REVIEW → UNDER_INVESTIGATION / CONFIRMED_RISK / CLEARED / ESCALATED`):

- `FIN_RULE_01_REPEAT_REFUNDS` (>= 3 refunds in 30 days)
- `FIN_RULE_02_EXCESSIVE_CANCELLATIONS` (>= 3 cancellations in 30 days)
- `FIN_RULE_03_MULTI_REFUND_SINGLE_PAYMENT` (>= 2 refunds against one payment)
- `FIN_RULE_04_UNUSUAL_ORDER_VALUE` (> 3x average order value and > ₹15,000)
- `FIN_RULE_05_HIGH_FREQ_TRANSACTIONS` (>= 5 orders in 24h)
- `FIN_RULE_06_REPEATED_FAILED_PAYMENTS` (>= 3 failed payments in 30 days)
- `FIN_RULE_07_WEBHOOK_REPLAY_OR_FAILURE` (ignored/failed payment webhooks)
- `FIN_RULE_08_DAILY_COUPON_LIMIT` (approaching >= 80% of `finance_daily_coupon_limit_inr`)
- `FIN_RULE_09_MERCHANT_PRICE_ANOMALY` (catalog quality reports with price anomalies)
- `FIN_RULE_10_DAILY_REFUND_LIMIT` (approaching >= 80% of `finance_daily_refund_limit_inr`)
