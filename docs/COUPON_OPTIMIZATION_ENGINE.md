# Coupon & Offer Optimization Engine

Implemented in `backend/app/modules/guardrail_cart_ledger/coupon_optimizer.py` using strictly deterministic `Decimal` arithmetic (`ROUND_HALF_UP` to ₹0.01). AI agents and LLMs can **never** invent, override, or apply unverified coupons.

## 1. Supported Scopes, Constraints & Funding Attribution

- **Scopes**: `PRODUCT` (restricted by `product_id` and/or `category_slug`), `MERCHANT` (`merchant_id`), and `CART` (entire universal cart).
- **Discount Types**: `PERCENTAGE` (capped by `max_discount_amount`) and `FLAT` (capped by eligible subtotal).
- **Eligibility Checks**:
  - `is_active` (`COUPON_INACTIVE`)
  - Validity window `valid_from <= now <= valid_until` (`COUPON_NOT_STARTED`, `COUPON_EXPIRED`)
  - Global cap `used_count < usage_limit` (`COUPON_EXHAUSTED`)
  - Per-user cap `COUNT(coupon_redemptions) < per_user_limit` (`COUPON_USER_LIMIT_REACHED`)
  - Scope match (`COUPON_MERCHANT_MISMATCH`, `COUPON_PRODUCT_MISMATCH`, `COUPON_CATEGORY_MISMATCH`)
  - Minimum eligible subtotal (`COUPON_MIN_ORDER_NOT_MET`)
  - Stacking rules (`COUPON_NOT_STACKABLE` if any coupon in a multi-coupon stack has `is_stackable=False` or shares a `stack_group`)
  - Growth Agent financial guardrail (`COUPON_MARGIN_GUARDRAIL_EXCEEDED` when combined discount exceeds `growth_max_discount_per_order_inr` or violates `growth_min_contribution_margin_pct`)
- **Funding Attribution**:
  - `PLATFORM`: 100% `platform_funded_inr`
  - `MERCHANT`: 100% `merchant_funded_inr`
  - `SHARED`: split via `merchant_funding_pct` with penny-reconciled `platform_funded_inr = discount - merchant_funded_inr`

## 2. Bounded Optimization Algorithm

1. Filter active coupons into individually eligible vs rejected (with explicit reason codes).
2. Cap candidates to the top `MAX_CANDIDATE_COUPONS = 16` by standalone INR savings.
3. Evaluate valid stackable combinations of size `1..MAX_STACK_SIZE (3)`, bounded strictly at `MAX_COMBINATIONS_EVALUATED = 256`.
4. Within each combination, apply scopes deterministically in `PRODUCT -> MERCHANT -> CART` order, allocating savings proportionally across eligible items with exact penny reconciliation (`allocate_amount_proportionally`).
5. Pick the combination minimizing `(final_payable_inr, coupon_count, sorted_codes)`.

## 3. Concurrency & Checkout Revalidation

During `confirm_checkout` and `payment.captured` webhook execution:
- All applied `Coupon` rows are locked in deterministic ID order via `SELECT ... FOR UPDATE`.
- Global `usage_limit`, `per_user_limit` (counted from `coupon_redemptions`), and `valid_until` are revalidated atomically under the lock.
- On payment capture, `Coupon.used_count` increments and `coupon_redemptions` inserts a unique `(coupon_id, order_id)` row — making concurrent over-redemption impossible.
