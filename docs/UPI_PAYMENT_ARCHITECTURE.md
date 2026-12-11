# Native UPI Payment & Settlement Architecture (Step 12)

## Overview

The Native UPI Payment & Settlement Engine (`backend/app/modules/payment_settlement/`) extends the Step 5–9 deterministic checkout & payment foundation with provider-agnostic UPI Intent, UPI Collect, immutable payment ledger tracking, server-side HMAC-SHA256 webhook verification, provider-backed refunds, daily settlement reconciliation, and a strict UPI AutoPay disabled-state safety boundary.

## Architecture Flow

```mermaid
flowchart LR
    U[Shopper / Checkout UI] -->|Explicit USER Confirmation| API[FastAPI /api/v1/payments/upi/*]
    API --> ENG[UpiPaymentSettlementEngine]
    ENG --> REG[PaymentProviderRegistry]
    REG --> SBX[LocalSandboxUpiProvider]
    REG -.->|Env Test Keys Only| RZP[RazorpayTestPaymentProvider]
    REG -.->|Env Sandbox Keys Only| CF[CashfreeSandboxPaymentProvider]
    SBX -->|HMAC-SHA256 Webhook| WH[/api/v1/payments/webhooks/{provider}]
    WH --> ENG
    ENG --> CHK[CheckoutExecutionService -> 1 Parent Order + Fulfillment Groups]
    ENG --> LEDG[(PostgreSQL: payments, payment_ledger_events, payment_webhooks, refunds, settlement_*)]
```

## Core Design Principles

1. **Deterministic Separation from LLMs**: AI agents and MCP tools NEVER initiate UPI Intent, UPI Collect, refunds, or AutoPay mandates. Every payment mutation enforces `explicit_user_confirmation=True` and `confirmation_actor="USER"` (`422 GUARDRAIL_VIOLATION` otherwise).
2. **Client Redirect Is Never Proof of Payment**: `POST /api/v1/payments/upi/{payment_reference}/return` always polls server-side provider state (`client_redirect_trusted=False`) and NEVER transitions a payment to `CAPTURED`. Only verified server-side provider status or authenticated HMAC-SHA256 webhook evidence can capture a payment and trigger order creation.
3. **Zero PCI / UPI PIN Storage**: Any request containing `upi_pin`, `mpin`, `pin`, `card_number`, or `cvv` is rejected with HTTP `422 PCI_SENSITIVE_DATA_PROHIBITED`. UPI VPAs are stored strictly masked (e.g., `aa***a@okhdfcbank`).
4. **Decimal INR Arithmetic**: Every monetary check, refund cap, and settlement discrepancy uses `Decimal` quantized to 2 decimal places (`INR` only).
