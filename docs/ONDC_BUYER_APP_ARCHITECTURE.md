# ONDC Beckn Buyer App Architecture (Step 11)

## Overview

The India Autonomous Agentic Commerce Platform includes a modular **ONDC Beckn v1.2.0 Buyer App (BAP)** connector located in `backend/app/modules/ondc_beckn/`. It integrates decentralized ONDC retail discovery and fulfillment into the existing PostgreSQL catalog, deterministic checkout validation, sandbox payment engine, and multi-merchant order-splitting lifecycle (Steps 1–10) without duplicating tables or weakening financial guardrails.

## Architectural Flow

```mermaid
flowchart LR
    U[Shopper / Next.js /ondc UI] --> API[FastAPI /api/v1/ondc/*]
    LG[LangGraph ondc_advisory Node] -->|Read-Only MCP Tools| API
    API --> SVC[OndcBuyerAppService]
    SVC --> SIGN[RFC 8032 Ed25519 + BLAKE-512 Signer]
    SVC --> SIM[Deterministic Beckn Simulator / Sandbox Gateway]
    SIM -->|Signed Async Callbacks| CB[/api/v1/ondc/callbacks/{action}]
    CB --> SVC
    SVC --> PG[(PostgreSQL: ondc_transactions, ondc_protocol_messages, ondc_dead_letters)]
    SVC --> ORD[(Existing Orders + MerchantFulfillmentGroups + Shipments + Payments)]
```

## Key Components

1. **Database Domain (`backend/app/domains/ondc/models.py`, migration `1e07a06ff91c`)**
   - `ondc_transactions`: Persists `transaction_id`, `correlation_id`, `user_id`, `environment`, `domain`, `protocol_version`, `lifecycle_state`, normalized offers, selected quotes, seller order references, `order_id`, and `simulated` flag.
   - `ondc_protocol_messages`: Immutable, PII-redacted audit log of outbound Beckn calls and inbound async callbacks with `ack_status`, `signature_verified`, `retry_count`, and unique `idempotency_key`.
   - `ondc_dead_letters`: Dead-letter queue capturing invalid signatures, schema failures, timestamp skew violations, out-of-order callbacks, and exhausted seller timeouts.
2. **Protocol Adapter (`backend/app/modules/ondc_beckn/service.py`)**
   - Implements all 7 outbound operations (`search`, `select`, `init`, `confirm`, `status`, `cancel`, `update`) and all 7 async callbacks (`on_search`..`on_update`).
   - Revalidates live PostgreSQL price, inventory, GST (`calculate_item_gst`), and merchant shipping (`calculate_merchant_shipping`) deterministically.
   - Splits confirmed multi-seller ONDC orders into **1 parent `Order`** + **per-seller `MerchantFulfillmentGroup` & `Shipment`** records compatible with Step 6 post-purchase and Step 9 parent-order status aggregation.
3. **Agent & MCP Boundary**
   - Exposes 3 strictly read-only MCP tools (`ondc_search_offers`, `ondc_explain_transaction`, `ondc_network_health`).
   - Adds advisory LangGraph node `ondc_advisory` (`intent="ONDC_DISCOVERY"`).
   - **Guardrail**: No LLM or MCP tool can confirm an ONDC order or initiate payment. `POST /api/v1/ondc/confirm` enforces `explicit_user_confirmation=True` and `confirmation_actor="USER"` (HTTP `422 GUARDRAIL_VIOLATION` otherwise).
4. **Simulator Disclosure**
   - In local/demo environments without real ONDC sandbox credentials, the connector operates strictly in `SIMULATOR_ONLY` mode using 3 deterministic local seller BPPs mapped to seeded PostgreSQL merchants. All API responses and UI cards explicitly display simulator disclosures.
