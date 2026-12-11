# Autonomous Purchase Authorization & Auto-Order Safety

This document defines the strict safety boundary between **autonomous monitoring/advisory recommendations** and **financial purchase authorization**.

## 1. Core Safety Invariants

1. **Ordinary Alerts Are Never Purchase Authorizations**:
   - Creating or triggering a `PRICE_DROP`, `RESTOCK`, or `BOTH` rule never adds items to a cart, never reserves stock, never creates a checkout session, and never initiates payment.
   - MCP tool `create_watch_rule` unconditionally strips `auto_order_enabled=False`, `auto_order_consent_confirmed=False`, and `auto_order_payment_auth_ref=None` so an AI agent cannot configure an auto-order mandate.
2. **Watchdog LangGraph Agent Is Strictly Advisory**:
   - The `price_watchdog` node may explain why a rule triggered, summarize `price_history_snapshots`, present live INR price/stock, and offer a `BUY_SIGNAL` / `GOOD_VALUE` / `WAIT_SIGNAL` recommendation.
   - It never invokes `confirm_checkout` or payment adapters.
3. **Auto-Order Pre-Authorization Guardrails (`POST /api/v1/watchdog/rules/{rule_id}/auto-order/evaluate`)**:
   Every evaluation checks all five requirements deterministically and logs `AUTO_ORDER_BLOCKED` to both `watch_rule_events` and `audit_logs` on any failure:
   - `AUTO_ORDER_NOT_AUTHORIZED`: Requires explicit `auto_order_enabled=True` AND `auto_order_consent_confirmed=True`.
   - `AUTO_ORDER_SPEND_CAP_MISSING` / `AUTO_ORDER_LIMIT_EXCEEDED`: Revalidates live price + Indian GST + merchant shipping via Step 9 deterministic calculators and rejects if `live_total_inr > auto_order_max_inr`.
   - `AUTO_ORDER_OFFER_UNAVAILABLE` / `AUTO_ORDER_OUT_OF_STOCK` / `AUTO_ORDER_TAX_INVALID` / `AUTO_ORDER_SHIPPING_INVALID`: Live catalog, stock, tax, and shipping eligibility must pass cleanly.
   - `AUTO_ORDER_PAYMENT_AUTH_UNAVAILABLE`: Requires a verified live payment mandate mechanism (`auto_order_payment_auth_enabled=True` + valid mandate reference).
   - `EXPLICIT_CHECKOUT_CONFIRMATION_REQUIRED`: Preserves Step 5's `explicit_user_confirmation=True`, `confirmation_actor="USER"` guardrail.

## 2. Current Environment Status & Simulator Disclosure

- **`AUTO_ORDER_PAYMENT_AUTH_ENABLED` is `False` by default** because no live UPI AutoPay / NPCI e-Mandate / Razorpay recurring authorization rail is integrated in this local platform.
- Consequently, **auto-order execution is disabled end-to-end** and every evaluation attempt returns HTTP `422 GUARDRAIL_VIOLATION` with explicit disclosure directing the shopper to complete checkout explicitly.
- Never claim production autonomous purchasing or live UPI AutoPay capability until a regulated payment mandate provider, PCI/NPCI compliance controls, and production reconciliation are implemented and audited.
