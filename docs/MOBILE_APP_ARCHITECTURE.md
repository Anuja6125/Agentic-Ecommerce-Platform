# Mobile App Architecture (React Native / Expo — Step 14)

## Overview

The mobile application lives in `mobile/` and delivers a native **iOS and Android** shopping client built with **Expo SDK 52**, **Expo Router v4**, **TypeScript**, and **TanStack Query v5**. It connects exclusively to the existing FastAPI backend (`/api/v1/*`) — zero backend logic is duplicated, zero secrets are bundled, and the existing Next.js web workspace (`frontend/`) remains untouched.

## Architecture Diagram

```mermaid
flowchart TB
    subgraph Mobile["Expo React Native App (mobile/)"]
        ONB[Welcome & Onboarding] --> TABS[Bottom Tab Navigator]
        TABS --> CHAT[Assistant Chat + Push-to-Talk Voice + Camera/Gallery Visual Search]
        TABS --> DISC[Product Discovery & Filters]
        TABS --> CART[Universal Multi-Merchant Cart + Coupon Optimizer]
        TABS --> ORD[Order Tracking & Resolution]
        TABS --> WL[Price-Drop & Restock Watchlist]
        TABS --> PROF[Preferences & DPDP Consents]
        DISC --> PROD[Product Detail & AI Comparison]
        CART --> CHK[Checkout Snapshot & Explicit Confirmation]
        CHK --> PAY[UPI Payment Status & Native Deep-Link]
    end

    Mobile --> TQ[TanStack Query + Reusable ApiClient]
    Mobile --> SESS[AsyncStorage Session Context]
    TQ -->|HTTPS/HTTP JSON| API[Existing FastAPI Modular Monolith :8000]
    PAY -.->|Linking.openURL upi://| UPI[Installed UPI App on Device]
    UPI -.->|agenticcommerce://payment-return| PAY
    PAY -->|Server-Side Poll & Webhook Verification| API
```

## Implemented Screens (All 10 Consumer Flows)

| # | Screen | Expo Router Route | Connected FastAPI Endpoints |
|---|---|---|---|
| 1 | Welcome & Onboarding | `app/index.tsx` | `GET /health/live`, `GET /api/v1/users` |
| 2 | Shopping Assistant Chat (+ Voice & Visual Search) | `app/(tabs)/chat.tsx` | `POST /api/v1/agents/chat`, `POST /api/v1/voice/consent`, `POST /api/v1/voice/turn`, `POST /api/v1/multimodal/visual-search`, `POST /api/v1/cart/items` |
| 3 | Product Search & Discovery | `app/(tabs)/discover.tsx` | `GET /api/v1/catalog/search`, `GET /api/v1/catalog/categories`, `POST /api/v1/cart/items`, `POST /api/v1/watchdog/rules` |
| 4 | Product Details & Comparison | `app/product/[id].tsx` | `GET /api/v1/catalog/products/{id}`, `POST /api/v1/agents/chat`, `POST /api/v1/cart/items`, `POST /api/v1/watchdog/rules` |
| 5 | Universal Cart (Grouped by Merchant) | `app/(tabs)/cart.tsx` | `POST /api/v1/checkout/validate`, `PATCH/DELETE /api/v1/cart/items/{id}`, `POST /api/v1/cart/{user_id}/refresh-prices`, `POST /api/v1/cart/{user_id}/coupons/optimize` |
| 6 | Checkout Summary & Explicit Confirmation | `app/checkout.tsx` | `POST /api/v1/checkout/sessions`, `POST /api/v1/checkout/sessions/{id}/cancel`, `GET /api/v1/payments/providers`, `POST /api/v1/payments/upi/intent`, `POST /api/v1/payments/upi/collect` |
| 7 | UPI Payment Status & Receipt | `app/payment/[ref].tsx` | `GET /api/v1/payments/upi/{ref}`, `POST /api/v1/payments/upi/{ref}/return`, `POST /api/v1/payments/upi/{ref}/simulate-webhook` |
| 8 | Order Tracking & Post-Purchase Support | `app/(tabs)/orders.tsx` | `GET /api/v1/orders`, `GET /api/v1/orders/{id}/tracking`, `POST /api/v1/orders/{id}/cancel`, `POST /api/v1/orders/{id}/returns`, `POST /api/v1/orders/{id}/refunds` |
| 9 | Price-Drop & Restock Watchlist | `app/(tabs)/watchlist.tsx` | `GET /api/v1/watchdog/rules`, `POST /api/v1/watchdog/rules/{id}/pause`, `POST /api/v1/watchdog/rules/{id}/resume`, `DELETE /api/v1/watchdog/rules/{id}`, `GET /api/v1/watchdog/products/{id}/price-history` |
| 10 | User Preferences & DPDP Consent Settings | `app/(tabs)/profile.tsx` | `GET /api/v1/users/{id}`, `PATCH /api/v1/users/{id}/preferences`, `POST /api/v1/voice/consent`, `POST /api/v1/watchdog/consent/whatsapp` |

## Security & Mobile Guardrails

- **Zero Secrets in App Bundle**: Only public `EXPO_PUBLIC_API_URL` and `EXPO_PUBLIC_APP_NAME` exist in mobile config. Webhook secrets, PSP secrets, and admin keys remain strictly server-side.
- **No UPI PIN / Raw Card Handling**: UPI Intent uses deep-link handoff; UPI Collect submits only VPA syntax (masked server-side).
- **Server-Side Payment Truth**: Deep-link returns (`agenticcommerce://payment-return?ref=...`) never mark orders paid; `/payment/[ref]` polls `/return` (`client_redirect_trusted=false`) and waits for authenticated server-side webhook capture.
- **Explicit Consent & Confirmation**: Voice recording requires explicit microphone permission + backend `VOICE_PROCESSING` consent; checkout requires explicit `USER` switch confirmation before calling UPI initiation.
