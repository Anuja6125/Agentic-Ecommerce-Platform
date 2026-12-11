# Step 16 — Security, Authentication & Reliability Audit

## 1. Executive Summary
This document records the security, authentication, authorization, and reliability audit performed across the FastAPI backend (`backend/`), Next.js web application (`frontend/`), and Expo React Native mobile application (`mobile/`).

**Key Boundary**: The platform is hardened for a **local/sandbox MVP demonstration**. Demo authentication, local payment/UPI simulators, simulated logistics tracking, and local ONDC Beckn/IGM simulators are explicitly isolated and blocked from starting in `APP_ENV=production`.

---

## 2. Demo Authentication vs. Production Authentication

| Aspect | Local / Sandbox Demo (`APP_ENV=development` / `test`) | Production Target (`APP_ENV=production`) |
|---|---|---|
| Auth Mode (`AUTH_MODE`) | `demo_jwt` — signed HS256 JWT issued by `POST /api/v1/auth/demo-login` for seeded demo accounts | `oidc_jwt` required (`enforce_production_safety` blocks `demo_jwt`) |
| Signing Secret | `DEMO_AUTH_JWT_SECRET` local default | Default secret rejected at startup; must be rotated via AWS Secrets Manager |
| Unauthenticated Shopper Requests | `REQUIRE_AUTHENTICATED_SHOPPER=false` by default for backward-compatible local testing; web and mobile clients always sign in and send `Authorization: Bearer <token>` | `REQUIRE_AUTHENTICATED_SHOPPER=true` mandatory at startup |
| Session Revocation | `POST /api/v1/auth/logout` revokes `jti` in Redis (`auth_revoked:<jti>`) with local in-memory fallback if Redis is down | Short-lived OIDC/Cognito access tokens + Redis/IdP revocation |
| UI Disclosure | Visible `Demo JWT` badge (web header) and `Demo JWT Session Active (Non-Production)` badge (mobile profile) with Sign Out | Standard OIDC login flow; demo account switcher removed |

---

## 3. Security & Authorization Controls Implemented

### A. Shopper Ownership & Anti-Spoofing (`backend/app/core/auth.py`, `auth_router.py`)
- Added `POST /api/v1/auth/demo-login`, `GET /api/v1/auth/me`, and `POST /api/v1/auth/logout`.
- Validated JWT signature, issuer (`agentic-commerce-demo`), audience (`shopper-api`), expiry (`401 SESSION_EXPIRED`), tampering (`401 AUTH_INVALID_TOKEN`), and revocation (`401 AUTH_SESSION_REVOKED`).
- Wired `OptionalShopperAuth` + `assert_actor_owns_user` / `resolve_scoped_user_id` across all shopper-scoped routers:
  - Users & preferences (`GET /users/{user_id}`, `PATCH /users/{user_id}/preferences`)
  - Universal cart & coupons (`/cart`, `/cart/{user_id}`, `/cart/items`, `/cart/{user_id}/coupons/*`)
  - Checkout sessions (`/checkout/validate`, `/checkout/sessions`, `/checkout/sessions/{id}`, `/confirm`, `/cancel`)
  - Payments (`/payments/upi/*`, `/payments/sandbox/status/{ref}`)
  - Orders, tracking, cancellations, returns, refunds, IGM grievances, notifications (`/orders/*`, `/returns/*`, `/refunds/*`, `/igm/issues/*`, `/notifications/*`)
  - Watchlists & voice consents (`/watchdog/*`, `/voice/consent`)
  - LangGraph agents (`/agents/chat`, `/agents/sessions/{id}`, `/agents/executions/{id}`, `/agents/feedback`)
  - ONDC buyer app user operations (`/api/v1/ondc/*`)
- Constant-time secret comparison (`hmac.compare_digest`) applied to `X-Ops-API-Key` (`autonomous_ops/auth.py`) and `X-Internal-API-Key` (`post_purchase/router.py`).

### B. API Security, Limits, CORS & Logging
- **Request Size Limits** (`backend/app/core/middleware.py`): Enforces `MAX_REQUEST_BODY_BYTES` (default 10 MB; media routes keep tighter 5 MB limits), returning `413 PAYLOAD_TOO_LARGE` for oversized payloads and `400 INVALID_CONTENT_LENGTH` for malformed headers.
- **Rate Limiting** (`backend/app/core/middleware.py`): Per-IP/route-bucket `API_RATE_LIMIT_PER_MINUTE` (default 300/min) backed by Redis `INCR`/`EXPIRE` with automatic local sliding-window fallback during Redis outages (`429 RATE_LIMIT_EXCEEDED`).
- **Security Headers**: Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Cache-Control: no-store` on `/api/*`.
- **CORS Tightening** (`backend/app/main.py`): Replaced wildcard `allow_headers=["*"]` with an explicit header allowlist while keeping `allow_credentials=True` scoped to `CORS_ORIGINS`.
- **Sensitive-Data Redaction** (`backend/app/core/logging.py`, `errors.py`): Redacts Bearer tokens, secrets/API keys/passwords, and full VPAs (`***@bank`) from structured JSON logs and strips sensitive `input` fields from Pydantic validation error details.
- **Agent & Payment Guardrails**: Verified `explicit_user_confirmation=True` and `confirmation_actor="USER"` are strictly required; webhook HMAC signatures and replay protection prevent duplicate orders; UPI AutoPay remains disabled (`auto_order_payment_auth_enabled=False`, `upi_autopay_enabled=False`).

---

## 4. Reliability & Resilience Findings
- **Redis Interruption & Recovery**: When Redis is unreachable, `/health/ready` degrades cleanly (`503`, `status="degraded"`) without crashing; rate limiting and token revocation automatically fall back to local in-memory stores.
- **PostgreSQL Pool & Recovery**: `DatabaseManager` uses `pool_pre_ping=True` and bounded connect timeouts (`5s`); `/health/ready` reports unhealthy status cleanly without exposing connection credentials.
- **Idempotency & Concurrency**: Verified cart version conflict guards, idempotent checkout session creation, duplicate webhook suppression (zero duplicate orders), and repeatable `alembic upgrade head` + `seed_database` execution (zero duplicate records).

---

## 5. Dependency Audit & Unresolved Risks
- **`frontend/` (`npm audit`)**: 5 vulnerabilities reported (2 moderate `@vitest/mocker`, 1 high `postcss` transitive inside `next@15`, 2 critical `tinypool` inside `vitest@3`). Fixing requires breaking major upgrades (`next@16`, `vitest@5`). Primarily dev/build-time tooling (`vitest`/`tinypool`); `postcss` runs at CSS build time only. Tracked for planned framework upgrade before production launch.
- **`mobile/` (`npm audit`)**: 46 vulnerabilities reported (36 moderate, 7 high, 3 critical), concentrated in Expo CLI / build tooling transitive dependencies (`@xmldom/xmldom`, `node-tar`, `uuid`, `@vitest/mocker`, `tinypool`). Not shipped inside runtime business APIs; scheduled for Expo SDK upgrade cycle.
- **Python (`backend/`)**: `pip-audit` is not installed in the local virtualenv; static lint (`ruff`) passed with 0 errors. Recommend adding `pip-audit` and `npm audit` gates to CI before production deployment.
- **Production Auth Provider**: OIDC/Cognito JWKS verification is a configuration boundary (`AUTH_MODE=oidc_jwt`) and is not yet wired to a live AWS Cognito user pool.
- **Simulators**: Payment gateway (`local_sandbox`), shipment tracking, reverse pickup, ONDC Beckn/IGM, and fallback voice/vision/notification adapters remain local simulators.
