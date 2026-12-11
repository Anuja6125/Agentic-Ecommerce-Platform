# Agent Workflows

## 1. Supervisor-Controlled LangGraph Flow

```mermaid
flowchart TD
    Start(["User Message via POST /api/v1/agents/chat"]) --> PersistUser["Validate User & Save USER Message"]
    PersistUser --> Supervisor["Supervisor Agent Node\n(Load Preferences + Classify Intent & Extract Entities)"]
    Supervisor --> Router{"Conditional Routing"}

    Router -->|"PRODUCT_SEARCH"| Discovery["Product Discovery Agent\n(search_catalog + Preference Boost)"]
    Router -->|"PRODUCT_COMPARISON"| Comparison["Product Comparison Agent\n(compare_products)"]
    Router -->|"CART_MANAGEMENT"| Cart["Shopping Cart Agent\n(get/add/remove/update cart)"]
    Router -->|"USER_MEMORY"| Memory["User Memory Agent\n(get/save user_preferences)"]
    Router -->|"CUSTOMER_SUPPORT"| Support["Customer Support Agent\n(orders, returns, tickets)"]
    Router -->|"GENERAL"| General["General Assistant Node"]
    Router -->|"LLMProviderError"| Finalize

    Discovery --> Finalize["Finalize Response Node\n(Unified Format + Demo Mode Label)"]
    Comparison --> Finalize
    Cart --> Finalize
    Memory --> Finalize
    Support --> Finalize
    General --> Finalize

    Finalize --> PersistLog["Persist ASSISTANT Message,\nAgentExecution, Steps & ToolCalls"]
    PersistLog --> Return(["Structured JSON Response"])
```

---

## 2. Example End-to-End Scenarios

### Scenario A: Natural-Language Product Discovery
- **Input**: `"I need running shoes under ₹2,500, size 9."`
- **Flow**: `supervisor` → `PRODUCT_SEARCH` (`max_price=2500`, `size="UK 9"`) → `product_discovery` → `search_catalog` (PostgreSQL) → returns top in-stock matches (e.g., *Campus First Breathable Mesh Running Shoes*, UK 9, INR selling price ≤ ₹2,500) + `ADD_TO_CART` actions.

### Scenario B: Cross-Product Comparison
- **Input**: `"Compare Nike Pegasus and Puma Velocity"`
- **Flow**: `supervisor` → `PRODUCT_COMPARISON` (`product_names=["Nike Pegasus", "Puma Velocity"]`) → `product_comparison` → `compare_products` → returns INR best prices, merchants, ratings, specifications, pros/cons, and best-value winner.

### Scenario C: Persistent Preference Memory + Personalized Search
- **Input 1**: `"Remember my shoe size is UK 8 and I prefer Adidas and Sony under 12000"`
- **Flow**: `supervisor` → `USER_MEMORY` → `user_memory` → `save_user_preferences` updates PostgreSQL `user_preferences`.
- **Input 2**: `"Find running shoes"` → `supervisor` preloads `user_preferences`, and `product_discovery` automatically applies saved shoe size (`UK 8`) and boosts `Adidas` in ranking.

### Scenario D: Universal Multi-Merchant Cart
- **Input**: `"Add Campus running shoes to my cart"` / `"Show my cart"`
- **Flow**: `supervisor` → `CART_MANAGEMENT` → `shopping_cart` → validates stock in `inventory`, snapshots merchant price in `cart_items`, recalculates GST and merchant delivery thresholds atomically, and returns updated cart summary.

### Scenario E: Order Tracking, Safe Returns & Support Tickets
- **Input 1**: `"Where is my order ORD-DEMO-2026-0001?"` → `customer_support` → `get_order_status` returns live order & Blue Dart shipment status.
- **Input 2**: `"Please cancel my order ORD-DEMO-2026-0001"` → `customer_support` → `create_return_request` validates cancellable status and creates a `PENDING` `RefundRequest` (`authorization_required=True`) without triggering any financial payout.
- **Input 3**: `"Create a support ticket for damaged box"` → `customer_support` → `create_support_ticket` persists a `TKT-...` ticket in PostgreSQL.
