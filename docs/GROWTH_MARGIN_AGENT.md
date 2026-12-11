# Growth & Margin Optimization Agent

## 1. Live Database Analytics

Endpoint: `GET /api/v1/ops/growth/insights`

Queries actual PostgreSQL tables (`carts`, `orders`, `order_items`, `applied_coupons`, `refunds`, `merchants`) to report:
- Cart abandonment rate & checkout conversion rate
- Average Order Value (INR) & repeat-buyer cohorts (`single_order_buyers`, `repeat_buyers_2_plus`, `abandoned_cart_shoppers`)
- Coupon redemptions, refund rate, and cancellation rate
- Per-merchant GMV & top-selling products

## 2. Deterministic Margin & Budget Guardrails

Endpoints:
- `POST /api/v1/ops/growth/campaigns/recommend`
- `GET /api/v1/ops/growth/campaigns`
- `POST /api/v1/ops/growth/campaigns/{campaign_id}/approve`
- `POST /api/v1/ops/growth/campaigns/{campaign_id}/activate`

Enforced controls (configurable in `Settings`):
- **Daily Marketing Spend Cap**: `growth_daily_spend_cap_inr` (default ₹25,000.00)
- **Minimum Contribution Margin**: `assumed_gross_margin_pct - discount_pct >= growth_min_contribution_margin_pct` (default 15.0%)
- **Max Discount Per Order**: `growth_max_discount_per_order_inr` (default ₹1,000.00)
- **Max Discount Per Customer**: `growth_max_discount_per_customer_inr` (default ₹2,000.00)
- **Duplicate Campaign Prevention**: Rejects overlapping pending/active campaigns for the same `campaign_type + target_cohort + merchant_id` (`409 DUPLICATE_GROWTH_CAMPAIGN`).
- **No Direct Price Mutation**: The Growth Agent never modifies `product_prices`.

## 3. Human Approval & DPDP Marketing Consent Enforcement

- Every campaign enters `PENDING_APPROVAL` and creates an `OperationsApproval`; activation before human approval is blocked (`409 CAMPAIGN_NOT_APPROVED`).
- On activation, each target shopper is checked against `user_consents` for granted, non-revoked `MARKETING_WHATSAPP` consent:
  - Consented users receive a clearly labelled simulated notification (`GrowthCampaignEvent.event_type = SENT_SIMULATED`).
  - Users without consent are skipped and audited (`GrowthCampaignEvent.event_type = SKIPPED_NO_CONSENT`).
