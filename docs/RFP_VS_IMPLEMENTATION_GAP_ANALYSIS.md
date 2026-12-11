# RFP vs. Actual Implementation — Honest Gap Analysis & Readiness Assessment

**Reference RFP**: `RFP-IND-AGENTIC-COMMERCE-2026-V3` (Full-Stack Autonomous Agentic Commerce Platform — India)  
**Assessment Date**: December 2026  
**Purpose**: Unfiltered engineering comparison between the 12-page Master RFP and the actual repository (`agentic-commerce`), prepared for external technical review.

---

## 1. Executive Verdict: Is This Production Ready?

**NO. This platform is NOT production-ready.**

It is a **working, well-tested local/sandbox MVP demonstration** built on a modular-monolith FastAPI backend, Next.js 15 web app, Expo React Native mobile app, PostgreSQL 16 (`pgvector`), and Redis 7. However, **all external network integrations, live payments, live logistics, production authentication, WhatsApp Business Flows, Temporal/Kafka distributed durability, and AWS Mumbai cloud infrastructure are either simulated locally or unprovisioned.**

| Dimension | Current Reality |
|---|---|
| **Local / Sandbox MVP Demo** | **Working & Verified** (`77` backend pytest tests, `16` web Vitest tests, `9` mobile Vitest tests, `11/11` Next.js routes, Android Hermes bundle export, headless Chrome E2E journey). |
| **Production Readiness** | **NOT READY.** Blocked by missing OIDC/Cognito auth, local-only payment/ONDC/logistics simulators, missing WhatsApp channel, unprovisioned AWS Mumbai infrastructure, and deferred dependency/security upgrades. |

---

## 2. Module-by-Module Comparison (RFP vs. Actual Codebase)

### 2.1 Architecture & Infrastructure (RFP Section 3 & 4.2)

| RFP Requirement | Actual Implementation | Status |
|---|---|---|
| **8 Independently Deployable Microservices** | Implemented as an **8-module modular monolith** inside one FastAPI process (`backend/app/modules/`). | **Partial** (modular boundaries exist; not separate microservices). |
| **Kong / Envoy API Gateway** | No Kong/Envoy gateway; FastAPI handles CORS, request size limits (`10 MB`), security headers, and Redis/local rate limiting directly. | **Missing** |
| **Temporal.io + Apache Kafka + Celery/BullMQ** | **Not deployed.** Watchdog polling and ops retries use local asyncio/DB leases (`WatchdogBackgroundWorker`), not Temporal or Kafka. | **Missing** |
| **Typesense + Qdrant / pgvector (1M+ SKUs)** | PostgreSQL 16 full-text search (GIN) + `pgvector` cosine similarity implemented; Typesense adapter exists but falls back locally when unconfigured. | **Partial** |
| **Headless Browser "Buy for Me" (Firecracker / gVisor)** | **Not implemented.** No Playwright/Browser-Use checkout agent or Firecracker microVM isolation exists. | **Missing** |
| **AWS Mumbai (`ap-south-1`) EKS, RDS Multi-AZ, KMS, OpenTelemetry, Prometheus, Grafana, Langfuse** | Local Docker Compose (`postgres` + `redis`) only. Terraform/AWS docs exist as blueprints; **no live AWS infrastructure is deployed**, and no OTel/Prometheus/Grafana/Langfuse stack is running. | **Missing** |

### 2.2 Consumer Shopping, Voice & Multimodal (RFP Section 2.1 & 4.1)

| RFP Requirement | Actual Implementation | Status |
|---|---|---|
| **LangGraph Multi-Agent Orchestrator & LiteLLM** | Implemented (`Supervisor`, `Product Discovery`, `Comparison`, `Cart`, `Checkout`, `User Memory`, `Customer Support`, `Watchdog`). Runs in **deterministic demo mode** when LLM API keys are unset. | **Built (Demo/Fallback Mode)** |
| **Streaming Generative UI (SSE JSON Cards)** | **Not streaming.** `/api/v1/agents/chat` returns a standard synchronous JSON payload (`AgentChatResponse`); no token-by-token SSE Generative UI streaming. | **Partial** |
| **Indic Voice (Sarvam AI / Bhashini, < 500ms)** | Provider-independent ASR/TTS interfaces + 9 Indic locales exist, but without Sarvam/Bhashini keys it runs **local simulated adapters**; `< 500ms` SLA is unverified. | **Simulated** |
| **Multimodal Visual Search (< 300KB compression)** | Image upload + attribute extraction interface exists with a **local deterministic demo adapter** when vision LLM keys are unset. | **Simulated** |
| **WhatsApp Business Cloud API & Flows** | **Not implemented.** Explicitly excluded; WhatsApp alerts are simulated/logged locally with DPDP consent flags. | **Missing** |
| **Price-Drop & Restock Watchdogs** | Persistent watch rules, DB-backed polling, and duplicate suppression work locally. **Auto-order execution is strictly disabled** (`auto_order_payment_auth_enabled=False`). | **Built (Auto-Order Disabled)** |

### 2.3 Universal Cart, Checkout & Payments (RFP Section 2.2 & 4.3)

| RFP Requirement | Actual Implementation | Status |
|---|---|---|
| **Cross-Merchant Universal Cart & Coupon Optimizer** | **Built & Verified.** Multi-merchant grouping, Decimal INR math, GST breakup, shipping estimates, and coupon optimization work against PostgreSQL. | **Built** |
| **Deterministic Checkout Guardrails** | **Built & Verified.** Immutable snapshots, cart versioning, idempotency keys, and mandatory explicit `USER` confirmation (`422 GUARDRAIL_VIOLATION` on agent bypass). | **Built** |
| **UPI Intent, Collect, RuPay CC, AutoPay** | `LocalSandboxPaymentAdapter` simulates UPI Intent, Collect, signed webhooks, and replay protection. **No live Razorpay/Cashfree/NPCI credentials**; **UPI AutoPay & RuPay CC on UPI are disabled**. | **Simulated / Disabled** |

### 2.4 Post-Purchase, ONDC & Autonomous Ops (RFP Section 2.3, 2.4, 5.2, 6)

| RFP Requirement | Actual Implementation | Status |
|---|---|---|
| **Tracking, Cancellations, Returns & Refunds** | **Built & Verified** against PostgreSQL (`PostPurchaseService`), including the **₹5,000 auto-approval ceiling** and human approval queue. Carrier tracking and reverse pickup are **local simulators**. | **Built (Simulated Carriers)** |
| **ONDC Beckn Buyer App & IGM** | Protocol schemas, signing/verification logic, and 7 lifecycle ops exist, running against a **local Beckn/IGM simulator**. **Not connected to live ONDC network.** | **Simulated** |
| **4 Autonomous Ops Agents & Governance Console** | `/ops` UI and 4 ops agent services (SRE, Catalog, Growth, Finance) exist with kill switches and RBAC (`X-Ops-API-Key`). SRE incident recovery and settlements use **local simulators** (no Kubernetes rollbacks or live PSP settlement files). | **Built (Simulated Ops)** |
| **DPDP Act & Security Controls** | Granular DPDP consents, `DELETE /api/v1/users/{id}`, log/error secret redaction, request size limits (`413`), rate limits (`429`), and HS256 **Demo JWT** auth are implemented. Production **OIDC/Cognito** is not wired. | **Partial (Demo Auth Only)** |

### 2.5 Mobile App & Play Store Readiness (RFP Section 4.1)

| RFP Requirement | Actual Implementation | Status |
|---|---|---|
| **Expo React Native App (iOS & Android)** | 10+ screens built (`mobile/`), API 36 (`targetSdkVersion: 36`) configured, `allowBackup: false`, HTTPS-only in production, `9/9` Vitest tests, `expo export --platform android` (`992` modules) passes. | **Built (Bundle Only)** |
| **Biometric Auth (FaceID/Fingerprint) & Live Emulator Run** | **Biometric gate not implemented.** `adb devices` showed **0 connected devices/emulators**, so live interactive mobile execution and phone screenshots are unverified. | **Unverified / Missing** |

---

## 3. Dependency & Security Audit Reality

- **Backend (`pip-audit`, 124 packages)**: **0 runtime vulnerabilities**; 1 dev-only finding (`pytest 8.4.2`, `PYSEC-2026-1845`).
- **Web (`npm audit`)**: **5 vulnerabilities** (`2 moderate`, `1 high` `postcss` via `next@15`, `2 critical` `tinypool` via `vitest@3`) — all require SemVer-major upgrades (`next@16`, `vitest@5`).
- **Mobile (`npm audit`)**: **46 vulnerabilities** (`36 moderate`, `7 high`, `3 critical`) locked inside Expo SDK 52 transitive tooling.

---

## 4. Critical Blockers to Reach Production (or Real External Beta)

1. **Authentication**: Replace `AUTH_MODE=demo_jwt` with real **AWS Cognito / OIDC** JWKS validation (`AUTH_MODE=oidc_jwt`).
2. **Cloud Hosting & Data Residency**: Provision **AWS Mumbai (`ap-south-1`)** ECS/EKS, RDS PostgreSQL Multi-AZ (`DB_SSL_MODE=require`), ElastiCache Redis, S3, and Secrets Manager.
3. **Live Integrations**: Configure real **Razorpay/Cashfree** PSP keys, **ONDC** subscriber registration/keys, **Sarvam/Bhashini** voice keys, **LLM** API keys, and **WhatsApp Business Cloud API** (if required).
4. **Durable Workflows**: Introduce **Temporal / Kafka** if long-running multi-day workflows must survive container restarts at scale.
5. **Observability & VAPT**: Wire OpenTelemetry/Prometheus/Grafana, run formal VAPT, and test on physical Android/iOS devices + Playwright/k6 load tests (`25,000` concurrent users in RFP is untested).

---

## 5. Summary Recommendation for Your MVP

- **For an Investor / Stakeholder Demo (Local or Staging)**: **Ready today** using `.\scripts\start-demo.ps1 -KeepAlive` (with honest disclosure that payments, ONDC, logistics, and AI fallbacks are simulated).
- **For Public Launch / Real Money / Google Play**: **Not ready.** Prioritize: (1) AWS Mumbai HTTPS deployment + Cognito auth, (2) Razorpay/Cashfree sandbox-to-live PSP onboarding, (3) Public Privacy Policy & Account Deletion URLs, and (4) Real Android device testing + `.aab` signing via EAS.
