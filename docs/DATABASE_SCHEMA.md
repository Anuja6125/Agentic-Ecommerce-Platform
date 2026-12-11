# Database Schema Reference

## 1. Overview & Engineering Principles

The **Agentic Commerce Platform** uses **PostgreSQL 16** with `pgvector` and `pgcrypto` extensions, managed through **SQLAlchemy 2.0 (asyncpg)** and **Alembic** migrations.

### Core Design Standards
- **Primary Keys**: UUIDv4 (`UUID`, PostgreSQL `gen_random_uuid()`) on every table.
- **Timestamps**: Timezone-aware UTC (`TIMESTAMPTZ`) `created_at` and `updated_at` columns across all tables.
- **Soft Deletion**: Nullable `deleted_at` (`TIMESTAMPTZ`, indexed) on business-critical entities (`users`, `user_addresses`, `merchants`, `product_categories`, `products`, `product_variants`, `product_reviews`, `orders`, `support_tickets`).
- **Financial Precision**: `NUMERIC(12, 2)` for all monetary values (`MONEY_TYPE`), `NUMERIC(5, 2)` for percentages/GST rates, and `NUMERIC(12, 6)` for LLM execution costs. Floating-point types are never used for financial fields.
- **Currency**: Explicit `currency VARCHAR(3)` defaulting to `'INR'`.
- **pgvector Readiness**: `vector(1536)` columns provisioned on `user_preferences.preference_embedding`, `products.embedding`, and `conversation_messages.embedding`.
- **Payment Security**: Raw card numbers, CVVs, and UPI PINs are strictly prohibited in schema design; only masked display hints (`upi_vpa_masked`, `card_last4`, `card_network`) and PSP references are stored.
- **Deterministic Naming Convention**: All constraints follow `pk_`, `fk_`, `uq_`, `ix_`, and `ck_` prefixes to ensure clean Alembic autogeneration and reversible downgrades.
- **Future Microservice Extraction**: Step 1 pre-provisioned schemas (`gateway`, `memory`, `catalog`, `commerce`, `ledger`, `payments`) remain intact in `infrastructure/postgres/init.sql` for future physical schema partitioning, while MVP relational tables live in `public` with strict cross-domain foreign key integrity.

---

## 2. Domain Table Inventory (44 Tables)

### A. User Management (`app/domains/users/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `users` | Core shopper accounts | `UNIQUE(email)`, `UNIQUE(phone)` | Partial active indexes on `email`, `phone` (`WHERE deleted_at IS NULL`) |
| `user_profiles` | Extended demographics (1:1) | `UNIQUE(user_id)` | `ix_user_profiles_user_id` |
| `user_addresses` | Indian delivery addresses (1:N) | FK `user_id -> users.id` | `ix_user_addresses_user_pincode`, `city`, `pincode` |
| `user_preferences` | Sizes, brands, budget, `vector(1536)` | `UNIQUE(user_id)`, `budget_max_inr >= budget_min_inr` | `ix_user_preferences_user_id` |
| `user_consents` | DPDP Act 2023 consent audit | `UNIQUE(user_id, consent_type, consent_version)`, `CHECK(consent_type)` | `user_id`, `consent_type` |

### B. Merchant Management (`app/domains/merchants/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `merchants` | Multi-merchant seller directory | `UNIQUE(code)`, `UNIQUE(gstin)`, `CHECK(integration_type IN ('ONDC','SHOPIFY','WOOCOMMERCE','DIRECT_D2C','DEMO_MERCHANT'))`, `CHECK(rating BETWEEN 0 AND 5)` | Partial index `(integration_type, status)` |
| `merchant_integrations` | Protocol/connector configs | `UNIQUE(merchant_id, integration_type)`, `CHECK(auth_scheme)`, `CHECK(status)` | `merchant_id` |
| `merchant_settings` | GST, delivery threshold, settlement rules (1:1) | `UNIQUE(merchant_id)`, `CHECK(default_gst_rate_pct BETWEEN 0 AND 28)` | `merchant_id` |

### C. Product Catalog (`app/domains/catalog/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `product_categories` | Hierarchical category taxonomy | `UNIQUE(slug)`, self-FK `parent_id` | `parent_id`, `name`, `slug` |
| `products` | Canonical products (`vector(1536)` ready) | `UNIQUE(slug)`, `CHECK(gst_rate_pct BETWEEN 0 AND 28)` | `(category_id, brand)`, partial active `name` |
| `product_variants` | SKU-level size/color variants | `UNIQUE(sku)` | `(product_id, size, color)`, `sku`, `barcode` |
| `product_images` | Product and variant media | `CHECK(display_order >= 0)` | `product_id`, `product_variant_id` |
| `product_attributes` | Filterable specifications | `UNIQUE(product_id, attribute_key)` | `(attribute_key, attribute_value)` |
| `product_reviews` | Verified shopper ratings & reviews | `CHECK(rating BETWEEN 1 AND 5)` | `(product_id, rating)`, `user_id` |
| `product_prices` | Merchant-specific INR pricing | `UNIQUE(product_variant_id, merchant_id)`, `CHECK(mrp >= selling_price >= 0)` | `(merchant_id, selling_price)`, `selling_price` |
| `inventory` | Real-time merchant stock & reservation | `UNIQUE(product_variant_id, merchant_id)`, `CHECK(0 <= reserved_quantity <= stock_quantity)` | `(merchant_id, stock_quantity)` |

### D. Universal Cart (`app/domains/cart/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `coupons` | Reusable platform & merchant coupons | `UNIQUE(code)`, `CHECK(discount_type IN ('PERCENTAGE','FLAT'))` | `code`, `merchant_id` |
| `carts` | Multi-merchant shopper cart with optimistic lock `version` | Partial `UNIQUE(user_id) WHERE status = 'ACTIVE'`, `CHECK(status)` | `user_id`, `session_id`, `status` |
| `cart_items` | Merchant-attributed items with INR price & GST snapshots | `UNIQUE(cart_id, product_variant_id, merchant_id)`, `CHECK(quantity BETWEEN 1 AND 50)` | `(cart_id, merchant_id)` |
| `applied_coupons` | Coupons applied to a cart | `UNIQUE(cart_id, coupon_code)` | `cart_id`, `coupon_code` |

### E. Order Management (`app/domains/orders/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `orders` | Master multi-merchant orders | `UNIQUE(order_number)`, `UNIQUE(idempotency_key)`, `CHECK(status IN 11 lifecycle states)` | `(user_id, status, created_at)` |
| `order_items` | Per-merchant line items | `CHECK(quantity > 0)`, `CHECK(item_status)` | `(order_id, merchant_id)`, `merchant_external_order_id` |
| `order_status_history` | Append-only lifecycle transitions | `CHECK(from_status)`, `CHECK(to_status)`, `CHECK(changed_by_type)` | `(order_id, created_at)` |
| `shipments` | Per-merchant parcel tracking | `CHECK(status)` | `(order_id, merchant_id)`, `tracking_number` |
| `returns` | Reverse logistics return requests | `UNIQUE(return_number)`, `CHECK(status)` | `order_id`, `user_id`, `merchant_id` |
| `refund_requests` | Shopper/system refund requests | `CHECK(amount > 0)`, `CHECK(status)` | `order_id`, `return_id`, `user_id` |

Supported Order Lifecycle States:
`CREATED` → `PAYMENT_PENDING` → `CONFIRMED` → `PROCESSING` → `SHIPPED` → `OUT_FOR_DELIVERY` → `DELIVERED`, plus `CANCELLED`, `RETURN_REQUESTED`, `RETURNED`, `REFUNDED`.

### F. Payment Management (`app/domains/payments/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `payments` | Payment intents & Razorpay/UPI references | `UNIQUE(idempotency_key)`, `UNIQUE(razorpay_order_id)`, `UNIQUE(provider_payment_id)`, `UNIQUE(transaction_reference)`, `CHECK(amount > 0)`, `CHECK(status)` | `(order_id, status)`, `(user_id, created_at)` |
| `payment_transactions` | Gateway authorize/capture/refund attempts | `UNIQUE(transaction_reference)`, `UNIQUE(idempotency_key)`, `CHECK(amount > 0)` | `payment_id`, `status` |
| `payment_webhooks` | Idempotent PSP webhook inbox | `UNIQUE(event_id)`, `CHECK(processing_status)` | `(provider, processing_status)`, `razorpay_order_id` |
| `refunds` | Executed PSP refunds | `UNIQUE(idempotency_key)`, `UNIQUE(provider_refund_id)`, `CHECK(amount > 0)` | `payment_id`, `order_id`, `status` |
| `settlement_records` | Per-merchant split settlement ledger | `UNIQUE(settlement_reference)`, `CHECK(status)` | `(merchant_id, status)`, `utr_number` |

### G. AI Agent Management (`app/domains/agents/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `agent_definitions` | Registered multi-agent graph nodes | `UNIQUE(name)`, `CHECK(agent_type)` | `name`, `agent_type` |
| `conversation_sessions` | Persistent omnichannel chat sessions | `UNIQUE(session_token)`, `CHECK(channel)`, `CHECK(status)` | `(user_id, status)`, `channel` |
| `conversation_messages` | Turn-by-turn message history (`vector(1536)` ready) | `CHECK(role)`, `CHECK(modality)` | `(session_id, created_at)` |
| `agent_executions` | End-to-end LLM & token telemetry | `CHECK(status)`, non-negative token & duration checks | `(agent_name, status, started_at)`, `user_id` |
| `agent_execution_steps` | Per-node LangGraph step traces | `CHECK(step_number >= 1)`, `CHECK(status)` | `(execution_id, step_number)`, `node_name` |
| `agent_tool_calls` | MCP & internal tool invocation logs | `CHECK(status)` | `(tool_name, status)`, `execution_id` |

### H. Autonomous Operations (`app/domains/operations/models.py`)
| Table | Purpose | Key Unique / Check Constraints | Key Indexes |
| --- | --- | --- | --- |
| `price_alerts` | Shopper target-price watchers | `CHECK(target_price > 0)`, `CHECK(status)` | `(product_id, status)`, `user_id` |
| `notifications` | Multi-channel notification log | `CHECK(channel)`, `CHECK(status)` | `(user_id, status)`, `notification_type` |
| `support_tickets` | Escalation & support tracking | `UNIQUE(ticket_number)`, `CHECK(priority)`, `CHECK(status)` | `(user_id, status)`, `order_id` |
| `merchant_onboarding_requests` | Merchant KYC & onboarding queue | `CHECK(integration_type)`, `CHECK(status)` | `contact_email`, `gstin`, `status` |
| `catalog_import_jobs` | Batch merchant catalog sync jobs | `CHECK(source_type)`, `CHECK(status)` | `(merchant_id, status)` |
| `audit_logs` | Append-only state & guardrail audit log | `CHECK(actor_type)` | `(resource_type, resource_id)`, `(actor_type, actor_id, created_at)` |
| `system_events` | Asynchronous domain event outbox | `CHECK(severity)` | `(event_type, processed)`, `correlation_id` |

---

## 3. Running Migrations & Seeding

```powershell
# Apply all Alembic migrations from an empty database
cd backend
.\.venv\Scripts\alembic.exe upgrade head

# Rollback all migrations cleanly
.\.venv\Scripts\alembic.exe downgrade base

# Seed realistic Indian demo data (idempotent — safe to run repeatedly)
.\.venv\Scripts\python.exe -m app.db.seed
```
