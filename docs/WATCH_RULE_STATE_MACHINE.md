# Watch Rule State Machine & Trigger Semantics

This document specifies all valid lifecycle states, trigger boundary conditions, and duplicate-alert suppression rules for `price_alerts`.

## 1. State Machine

```mermaid
stateDiagram-v2
    [*] --> ACTIVE : Shopper creates rule (baseline snapshot captured)
    ACTIVE --> PAUSED : User pauses or max retries exceeded
    PAUSED --> ACTIVE : User resumes (if not expired)
    ACTIVE --> TRIGGERED : Price <= target OR stock False -> True
    TRIGGERED --> ACTIVE : User resumes or updates target price
    TRIGGERED --> PAUSED : User pauses
    ACTIVE --> EXPIRED : Poll observes expires_at <= now
    PAUSED --> EXPIRED : Resume attempted after expires_at
    ACTIVE --> CANCELLED : User deletes rule
    PAUSED --> CANCELLED : User deletes rule
    TRIGGERED --> CANCELLED : User deletes rule
    EXPIRED --> [*]
    CANCELLED --> [*]
```

## 2. Exact Trigger & Deduplication Rules

1. **Price-Drop (`PRICE_DROP` or `BOTH`)**:
   - Evaluates lowest live `ProductPrice.selling_price` (in INR `Decimal`) across active merchants (or the restricted `merchant_id`).
   - Triggers **only** when:
     - `current_in_stock == True`
     - `current_price <= target_price`
     - `last_triggered_price is None` **or** `current_price < last_triggered_price`
   - Duplicate Suppression:
     - Rule transitions to `TRIGGERED`, storing `last_triggered_price = current_price`.
     - Even if the user immediately resumes the rule (`ACTIVE`), polling again at the same unchanged price produces **zero** duplicate alerts unless the price drops strictly lower.
     - Both `WatchRuleEvent.idempotency_key` and `Notification.dedup_key` encode `WATCH_PRICE:{alert_id}:{current_price}:{merchant_id}`.

2. **Restock (`RESTOCK` or `BOTH`)**:
   - Rule creation records live baseline `last_in_stock` (`False` when unavailable, `True` when available).
   - Triggers **only** on a true state transition `previous_in_stock is False and current_in_stock is True`.
   - Re-polling while the item remains in stock emits `POLL_CHECKED` and **zero** duplicate alerts.

3. **Paused, Expired & Cancelled Safety**:
   - The worker query strictly filters `WHERE status = 'ACTIVE'`. Paused, triggered, expired, and cancelled rules are never alerted.
   - Rules past `expires_at` transition to `EXPIRED` on the next poll without firing an alert.
