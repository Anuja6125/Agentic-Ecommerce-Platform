# Universal Cart Architecture (Cross-Merchant Ledger)

> **Step 09 Deliverable** — Deterministic cross-merchant universal cart, ledger versioning, idempotent cart mutations, price-change detection without silent overwrites, and merchant-grouped checkout integration.

## 1. Repository Inspection & Gap Summary

Before Step 09, the platform had a single active `Cart`, `CartItem`, `AppliedCoupon`, `CheckoutSession`, `InventoryReservation`, and `Shipment` per merchant. Step 09 closed the following gaps additively without duplicating any commerce models:

- **Cart Mutation Idempotency & Concurrency**: Added `cart_mutation_idempotency` table plus `expected_cart_version` optimistic locking (`409` conflict) and `user_id` ownership verification (`403 CART_OWNERSHIP_DENIED`) on `PATCH /api/v1/cart/items/{item_id}` and `DELETE /api/v1/cart/items/{item_id}`.
- **Non-Silent Price Changes**: Added `GET /api/v1/cart/{user_id}/summary` and `POST /api/v1/cart/{user_id}/refresh-prices` so price drift is surfaced explicitly (`price_changes_detected=True`) and only synchronized when the shopper confirms.
- **No Fabricated Shipping/Tax Config**: Replaced silent fallback shipping defaults with explicit `MISSING_SHIPPING_CONFIGURATION` and `MISSING_TAX_CONFIGURATION` validation errors.
- **Multi-Coupon Optimization & Redemptions**: Extended `coupons` (`scope`, `category_slug`, `product_id`, `per_user_limit`, `funding_source`, `merchant_funding_pct`, `is_stackable`, `stack_group`) and added `coupon_redemptions` with unique `(coupon_id, order_id)`.
- **Explicit Child Fulfillment Groups**: Added `merchant_fulfillment_groups` (`MFG-...`) linked to parent `Order` and per-merchant `Shipment`.

## 2. Architecture Flow

```mermaid
flowchart TD
    UI["Next.js Universal Cart & Checkout UI (/checkout)"]
    CART["Cart Router (/api/v1/cart/*)"]
    VAL["CheckoutValidationEngine"]
    TAX["Shipping & GST Calculator (pricing_shipping_gst.py)"]
    OPT["CouponOptimizationEngine (coupon_optimizer.py)"]
    CHK["CheckoutExecutionService (Row-Locked State Machine)"]
    PAY["LocalSandboxPaymentAdapter (Simulated Only)"]
    SPLIT["Order Splitting -> Parent Order + MerchantFulfillmentGroups + Shipments"]
    PP["Step 6 PostPurchaseService (Tracking, Cancels, Returns, Refunds)"]

    UI --> CART --> VAL
    VAL --> TAX
    VAL --> OPT
    UI --> CHK --> VAL
    CHK -->|"Explicit USER Confirm Only"| PAY --> SPLIT --> PP
```

## 3. Universal Cart API Endpoints

| Method | Path | Capabilities |
|---|---|---|
| `POST` | `/api/v1/cart` | Create or retrieve active universal cart |
| `GET` | `/api/v1/cart/{user_id}` | Fetch raw cart ledger with version & snapshots |
| `GET` | `/api/v1/cart/{user_id}/summary` | Merchant-grouped cart with live stock, shipping, GST, return window, price-change flags |
| `GET` | `/api/v1/cart/{user_id}/shipping-tax-preview` | Explicit merchant shipping & CGST/SGST tax preview |
| `POST` | `/api/v1/cart/items` | Add merchant SKU with `idempotency_key` & stock check |
| `PATCH` | `/api/v1/cart/items/{item_id}` | Update quantity with ownership, `expected_cart_version`, and `idempotency_key` |
| `DELETE` | `/api/v1/cart/items/{item_id}` | Remove item with ownership, `expected_cart_version`, and `idempotency_key` |
| `POST` | `/api/v1/cart/{user_id}/refresh-prices` | Explicit shopper-triggered snapshot price sync |
| `POST` | `/api/v1/cart/{user_id}/coupons/optimize` | Bounded multi-coupon evaluation & lowest-payable preview |
| `POST` | `/api/v1/cart/{user_id}/coupons/apply` | Persist validated/optimized coupon stack with idempotency |
