# Entity Relationships

## 1. Core Commerce & Catalog ER Diagram

```mermaid
erDiagram
    users ||--o| user_profiles : "has profile"
    users ||--o{ user_addresses : "has addresses"
    users ||--o| user_preferences : "has preferences"
    users ||--o{ user_consents : "grants consents"
    users ||--o{ carts : "owns carts"
    users ||--o{ orders : "places orders"
    users ||--o{ product_reviews : "writes reviews"

    merchants ||--o{ merchant_integrations : "connects via"
    merchants ||--o| merchant_settings : "configured by"
    merchants ||--o{ product_prices : "sets INR prices"
    merchants ||--o{ inventory : "tracks stock"

    product_categories ||--o{ product_categories : "parent of"
    product_categories ||--o{ products : "categorizes"
    products ||--o{ product_variants : "has SKUs"
    products ||--o{ product_images : "has media"
    products ||--o{ product_attributes : "has specs"
    products ||--o{ product_reviews : "receives"

    product_variants ||--o{ product_prices : "priced per merchant"
    product_variants ||--o{ inventory : "stocked per merchant"

    carts ||--o{ cart_items : "contains"
    carts ||--o{ applied_coupons : "applies"
    coupons ||--o{ applied_coupons : "referenced by"
    merchants ||--o{ cart_items : "fulfills item"
    product_variants ||--o{ cart_items : "selected SKU"

    orders ||--o{ order_items : "contains"
    orders ||--o{ order_status_history : "audit trail"
    orders ||--o{ shipments : "shipped via"
    orders ||--o{ returns : "has returns"
    orders ||--o{ refund_requests : "has refund requests"
    merchants ||--o{ order_items : "fulfills"
    merchants ||--o{ shipments : "dispatches"
    returns ||--o{ refund_requests : "triggers"
```

## 2. Payments, AI Agents & Autonomous Operations ER Diagram

```mermaid
erDiagram
    orders ||--o{ payments : "paid by"
    users ||--o{ payments : "initiates"
    payments ||--o{ payment_transactions : "attempts"
    payments ||--o{ payment_webhooks : "notified via"
    payments ||--o{ refunds : "refunded via"
    payments ||--o{ settlement_records : "settled via"
    merchants ||--o{ settlement_records : "receives payout"
    refund_requests ||--o{ refunds : "fulfilled by"

    agent_definitions ||--o{ agent_executions : "instantiates"
    users ||--o{ conversation_sessions : "chats in"
    conversation_sessions ||--o{ conversation_messages : "contains turns"
    conversation_sessions ||--o{ agent_executions : "triggers"
    agent_executions ||--o{ agent_execution_steps : "executes nodes"
    agent_executions ||--o{ agent_tool_calls : "invokes tools"
    agent_execution_steps ||--o{ agent_tool_calls : "calls within step"

    users ||--o{ price_alerts : "watches"
    products ||--o{ price_alerts : "monitored by"
    users ||--o{ notifications : "receives"
    users ||--o{ support_tickets : "opens"
    orders ||--o{ support_tickets : "relates to"
    merchants ||--o{ merchant_onboarding_requests : "onboards"
    merchants ||--o{ catalog_import_jobs : "syncs catalog"
```

## 3. Key Relationship Highlights

1. **Multi-Merchant Same-Product Offers**: `products` represent canonical products and `product_variants` represent unique SKUs (`size`, `color`). Multiple merchants link to the same `product_variant_id` through `product_prices(product_variant_id, merchant_id)` and `inventory(product_variant_id, merchant_id)`, allowing live cross-merchant price and stock comparison.
2. **Multi-Merchant Universal Cart**: A shopper holds at most one `ACTIVE` cart (enforced via partial unique index `uq_carts_one_active_per_user`). `cart_items` has a composite unique constraint on `(cart_id, product_variant_id, merchant_id)`, enabling items from multiple merchants in the same cart with independent price snapshots, GST, and per-merchant delivery threshold calculations.
3. **Order Conversion & Inventory Reservation**: Converting a cart into an `Order` locks both the `carts` row and each `inventory` row (`SELECT ... FOR UPDATE`), reserves stock (`reserved_quantity += quantity`), captures immutable address/price snapshots, records the initial `order_status_history` entry, and marks the cart `CONVERTED` atomically.
4. **Payment Idempotency**: `payments.idempotency_key`, `payment_transactions.idempotency_key`, `refunds.idempotency_key`, and `payment_webhooks.event_id` enforce strict database-level uniqueness to prevent double-charging or duplicate webhook processing across flaky mobile networks.
5. **AI Agent Traceability**: Every autonomous request is linked across `conversation_sessions` → `agent_executions` → `agent_execution_steps` → `agent_tool_calls`, capturing selected LLM, token usage, latency, and MCP tool payloads for full observability.
