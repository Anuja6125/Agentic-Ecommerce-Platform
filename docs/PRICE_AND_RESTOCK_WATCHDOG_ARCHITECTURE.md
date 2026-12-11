# Price-Drop & Restock Watchdog Architecture

> **Step 10 Deliverable** — User-controlled price-drop and restock monitoring backed by PostgreSQL lease locking, isolated local scheduling, DPDP-gated notifications, and an advisory LangGraph Watchdog agent.

## 1. Architecture Overview

```mermaid
flowchart TD
    UI["Next.js Catalog & /watchlist UI"]
    API["FastAPI Watchdog Router (/api/v1/watchdog/*)"]
    SVC["PriceRestockWatchdogService"]
    WKR["WatchdogBackgroundWorker (Local AsyncIO Scheduler)"]
    PG["PostgreSQL (price_alerts, price_history_snapshots, watch_rule_events, watchdog_poll_runs)"]
    CAT["Live ProductPrice & Inventory Tables"]
    NOTIF["Step 6 NotificationDispatcher (IN_APP + Consent-Gated Simulated WHATSAPP)"]
    AGENT["LangGraph price_watchdog Node (Strictly Advisory)"]

    UI --> API --> SVC --> PG
    WKR -->|"Poll Interval + Startup Crash Recovery"| SVC
    SVC -->|"SELECT ... FOR UPDATE SKIP LOCKED"| PG
    SVC --> CAT
    SVC --> NOTIF
    AGENT -->|"Read-Only MCP Tools"| SVC
```

## 2. Database Design (Additive, Zero Duplication)

Alembic migration `7f2bece3522d_add_step10_price_and_restock_watchdog.py` extends the existing Step 2 `price_alerts` table and adds three audit/history tables:

- **`price_alerts` (extended)**: Supports `rule_type` (`PRICE_DROP`, `RESTOCK`, `BOTH`), optional `merchant_id`, `notification_channels` (JSONB), `expires_at`, `last_checked_price`, `last_checked_at`, `last_in_stock`, `last_triggered_price`, `last_triggered_stock`, `trigger_count`, `retry_count`, `last_error`, `locked_by_worker`, `locked_until`, and disabled-by-default `auto_order_*` pre-authorization metadata.
- **`price_history_snapshots`**: Time-series observations of live `selling_price`, `mrp`, `available_quantity`, and `in_stock` per product/variant/merchant.
- **`watch_rule_events`**: Append-only event log (`CREATED`, `UPDATED`, `PAUSED`, `RESUMED`, `CANCELLED`, `EXPIRED`, `POLL_CHECKED`, `PRICE_DROP_TRIGGERED`, `RESTOCK_TRIGGERED`, `AUTO_ORDER_BLOCKED`, `POLL_FAILED`) with unique `idempotency_key` deduplication.
- **`watchdog_poll_runs`**: Durable polling run audit log tracking `rules_claimed`, `rules_processed`, `alerts_triggered`, `errors_count`, and `recovered_stale_locks`.

## 3. Durable Concurrency, Retries & Local Scheduler Limitation

- **Concurrency Isolation**: Workers claim batches using `SELECT ... FROM price_alerts WHERE status = 'ACTIVE' AND (locked_until IS NULL OR locked_until <= NOW()) FOR UPDATE SKIP LOCKED`, immediately stamping `locked_by_worker` and `locked_until`. Multiple concurrent workers can never process the same rule simultaneously.
- **Restart & Crash Recovery**: On startup (and every poll cycle), `recover_stale_work()` releases expired leases (`locked_until <= NOW()`) and marks abandoned `RUNNING` poll runs as `RECOVERED` so pending work resumes cleanly after an application restart.
- **Bounded Retries**: Transient rule errors increment `retry_count` and log `POLL_FAILED`; reaching `watchdog_max_retries` (default 3) pauses the failing rule cleanly.
- **Documented Scheduler Limitation**: No external workflow engine (Temporal, Celery, or Kafka) is introduced. Scheduling runs in an isolated in-process asyncio worker (`WatchdogBackgroundWorker`) inside the FastAPI lifespan. In multi-replica production deployments, PostgreSQL `SKIP LOCKED` safely coordinates replicas, while high-scale horizontal scheduling should move the worker loop into a dedicated worker container or managed scheduler.

## 4. DPDP Consent & Notifications

- Reuses Step 6 `NotificationDispatcher` (`dedup_key` unique constraint).
- `IN_APP` alerts deliver for every rule configured with `"IN_APP"`.
- `WHATSAPP` alerts require `"WHATSAPP"` in `notification_channels` **and** active, unrevoked purpose-specific DPDP consent `MARKETING_WHATSAPP` (`POST /api/v1/watchdog/consent`). All local WhatsApp deliveries use `LocalNotificationSimulator` and are explicitly marked `simulated=True`.
