# UPI AutoPay Authorization Boundary & Safety Guardrails

## Current Status: DISABLED BY DEFAULT

Both feature flags remain strictly disabled:
- `UPI_AUTOPAY_ENABLED = False`
- `AUTO_ORDER_PAYMENT_AUTH_ENABLED = False`
- `provider_mandate_support_verified = False`

No local simulator or unconfigured PSP adapter is allowed to fabricate a successful NPCI UPI AutoPay mandate or debit execution.

## Mandatory Safety Rules

1. **Saved Payment Methods != Mandate**: A masked VPA (`aa***a@okhdfcbank`), previous UPI payment, or Step 10 price-drop watch rule NEVER constitutes authorization to debit a shopper's account.
2. **Explicit Provider Mandate Auth Required**: Enabling AutoPay in the future requires a verified Razorpay/Cashfree/NPCI e-Mandate registration and authentication flow, explicit per-order cap (`upi_autopay_max_per_order_inr`, default ₹5,000), explicit monthly cap (`upi_autopay_monthly_cap_inr`, default ₹15,000), revocation support, and pre-debit notification compliance.
3. **LLM / Agent Isolation**:
   - Any `AGENT` or `SYSTEM` call to `POST /api/v1/payments/autopay/mandates` is rejected with HTTP `422 GUARDRAIL_VIOLATION` and logged in `audit_logs`.
   - Any `USER` call while disabled is rejected with HTTP `403 AUTOPAY_DISABLED` and logged in `audit_logs`.
4. **Transparent UI Disclosure**: `GET /api/v1/payments/autopay/capabilities` drives a visible disabled-state notice on the `/checkout` page so shoppers and reviewers clearly see that AutoPay is not enabled.
