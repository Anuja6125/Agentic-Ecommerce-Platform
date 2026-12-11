# Database & Environment Audit (Step 13)

**Audit Date**: 2026-12-09 (Post-Steps 1–12)
**Target Region**: AWS Mumbai (`ap-south-1`)

---

## 1. Current Database Configuration

| Attribute | Verified Value | Source |
|---|---|---|
| **Database Engine** | PostgreSQL 16 with `pgvector` `1.0.0` & `pgcrypto` | `docker-compose.yml` (`pgvector/pgvector:pg16`), `infrastructure/postgres/init.sql` |
| **Async Driver / ORM** | `SQLAlchemy 2.0` (`asyncpg` driver) + `Alembic` async env | `backend/app/core/database.py`, `backend/alembic/env.py` |
| **Docker Compose Service** | `postgres` (container: `agentic-commerce-postgres`, port `5432`) | `docker-compose.yml` |
| **Database Name** | `agentic_commerce` (configurable via `POSTGRES_DB` / `DATABASE_URL`) | `.env.example`, `backend/app/core/config.py` |
| **Primary Env Variable** | `DATABASE_URL` (`postgresql+asyncpg://...`) + `DB_SSL_MODE` (`disable` locally, `require` for AWS RDS) | `backend/app/core/config.py` |
| **SQLite / Fallback Usage** | **None.** Zero SQLite references exist anywhere in `backend/app/` or `frontend/src/`. | Verified via repository-wide scan |
| **Hardcoded Prod Endpoints / Creds** | **None.** Zero hardcoded `rds.amazonaws.com`, `rzp_live_*`, or production secrets exist in source code. | Verified via repository-wide scan |

---

## 2. Alembic Migration Chain & Fresh-DB Verification

All **10 linear migrations** (single head, zero branches) were verified on a brand-new empty PostgreSQL database (`agentic_commerce_step13_audit`, dropped after audit):

| Order | Revision ID | Description |
|---|---|---|
| 1 | `7e2aac89d350` | `initial_agentic_commerce_schema` (Steps 1–2 core 8 domains) |
| 2 | `f03fbee0c1b3` | `add_catalog_fts_and_vector_indexes` (Step 4 GIN FTS + pgvector HNSW) |
| 3 | `8fb0df5cbfa4` | `add_checkout_sessions_and_reservations` (Step 5 deterministic checkout) |
| 4 | `44679fde127d` | `add_post_purchase_lifecycle_tables` (Step 6 tracking, returns, IGM) |
| 5 | `abca180f01c9` | `add_autonomous_operations_tables` (Step 7 SRE, Catalog, Growth, Finance ops) |
| 6 | `27dba759c2bd` | `add_voice_and_multimodal_tables` (Step 8 Indic voice & visual search) |
| 7 | `62510ffd787d` | `add_step9_universal_cart_coupons_and_fulfillment_groups` (Step 9 universal cart & order splitting) |
| 8 | `7f2bece3522d` | `add_step10_price_and_restock_watchdog` (Step 10 watch rules, history, poll runs) |
| 9 | `1e07a06ff91c` | `add_step11_ondc_beckn_tables` (Step 11 ONDC transactions, signed messages, DLQ) |
| 10 | `019cecc5f5db` **(head)** | `add_step12_upi_ledger_and_settlements` (Step 12 UPI ledger & settlement reconciliation) |

### Live Fresh-Database Verification Results
- **Empty DB -> `alembic upgrade head`**: Passed (exit 0) -> **76 public tables** (75 application tables + `alembic_version`), `pgvector 1.0.0` active.
- **Reproducible Seed (`seed_database`)**: Executed twice consecutively -> identical counts on Pass 1 and Pass 2 (zero duplicates):
  `merchants=3, product_categories=5, products=30, product_variants=60, product_prices=140, inventory=140, product_reviews=60, users=2, user_addresses=3, user_preferences=2, coupons=7, agent_definitions=6, orders=1, payments=1`.
- **Full Reversibility (`head -> base -> head`)**: Passed (exit 0).

---

## 3. Environment & Secrets Classification

> **Security Note**: Actual values from local `.env` are intentionally omitted. In the audited local workspace, `.env` has local Postgres/Redis/URL defaults populated and all external provider API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `SARVAM_API_KEY`, `BHASHINI_API_KEY`, `RAZORPAY_TEST_*`, `CASHFREE_SANDBOX_*`, `ONDC_SIGNING_*`) are unset/empty.

### A. Required for Local Demo
| Variable | Purpose |
|---|---|
| `APP_ENV` (`development`) | Runtime environment mode |
| `AWS_REGION` (`ap-south-1`) | Data residency region metadata |
| `DATABASE_URL` | Async PostgreSQL connection string (`postgresql+asyncpg://...`) |
| `DB_SSL_MODE` (`disable` locally) | PostgreSQL TLS toggle |
| `REDIS_URL` | Redis 7 connection string (`redis://localhost:6379/0`) |
| `CORS_ORIGINS` | Allowed frontend origins (`http://localhost:3000,http://127.0.0.1:3000`) |
| `NEXT_PUBLIC_APP_NAME`, `NEXT_PUBLIC_API_URL`, `INTERNAL_API_URL` | Next.js frontend public & SSR backend URLs |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` | Docker Compose PostgreSQL bootstrap |

### B. Optional Integrations (Transparent Local Fallbacks When Unset)
| Group | Variables | Fallback Behavior When Unset |
|---|---|---|
| **LLM / Orchestration** | `LITELLM_DEFAULT_MODEL`, `LITELLM_FALLBACK_MODELS`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `QWEN_API_KEY` | Explicitly labelled Deterministic Demo Mode |
| **Embeddings & Search** | `EMBEDDING_MODEL`, `TYPESENSE_URL`, `TYPESENSE_API_KEY`, `TYPESENSE_COLLECTION` | PostgreSQL FTS GIN + deterministic local embedding fallback |
| **Indic Voice & Vision** | `ASR_PROVIDER`, `TTS_PROVIDER`, `VISION_PROVIDER`, `SARVAM_API_KEY`, `BHASHINI_API_KEY`, `BHASHINI_USER_ID`, `VISION_MODEL` | Clearly labelled local demo ASR/TTS/Vision adapters |
| **ONDC Beckn Sandbox** | `ONDC_ENV`, `ONDC_BAP_ID`, `ONDC_BAP_URI`, `ONDC_SUBSCRIBER_UNIQUE_KEY_ID`, `ONDC_SIGNING_PRIVATE_KEY_B64`, `ONDC_SIGNING_PUBLIC_KEY_B64`, `ONDC_GATEWAY_URL`, `ONDC_REGISTRY_URL` | Local 3-seller Beckn v1.2.0 simulator (`SIMULATOR_ONLY`) |
| **UPI Sandbox PSPs** | `PAYMENT_DEFAULT_PROVIDER`, `RAZORPAY_TEST_KEY_ID`, `RAZORPAY_TEST_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `CASHFREE_SANDBOX_APP_ID`, `CASHFREE_SANDBOX_SECRET_KEY`, `CASHFREE_WEBHOOK_SECRET` | Local UPI Intent/Collect/Settlement simulator (`local_sandbox`) |

### C. Required for AWS Mumbai (`ap-south-1`) Production Deployment
| Variable | Requirement & Production Safety Rule (`enforce_production_safety`) |
|---|---|
| `APP_ENV=production` | Activates fail-fast production configuration guardrails |
| `DATABASE_URL` | Must point to private Amazon RDS endpoint (never `localhost` / `change_me_local_dev`) |
| `DB_SSL_MODE=require` | Mandatory TLS encryption in transit to RDS PostgreSQL |
| `REDIS_URL` | Private Amazon ElastiCache Redis 7 (`rediss://...` with transit encryption) |
| `CORS_ORIGINS` | Explicit HTTPS production domain(s) (never `http://localhost`) |
| `S3_MEDIA_BUCKET` | Private encrypted S3 bucket in `ap-south-1` with 1-day lifecycle expiry |
| `OPS_API_KEY`, `INTERNAL_TRACKING_API_KEY` | High-entropy secrets injected from AWS Secrets Manager (demo defaults rejected) |
| `PAYMENT_SANDBOX_ENABLED=false` + Real PSP keys | `local_sandbox` is rejected in `APP_ENV=production` |
| `ONDC_ENV=production` (or `sandbox` in staging) | `ONDC_ENV=simulator` is rejected in `APP_ENV=production` |
| `UPI_AUTOPAY_ENABLED=false`, `AUTO_ORDER_PAYMENT_AUTH_ENABLED=false` | Remain disabled until verified NPCI e-Mandate auth is implemented |

---

## 4. Database Safety, Backup & Recovery

1. **Production Fail-Fast Guardrail**: Added `Settings.enforce_production_safety()` in `backend/app/core/config.py` so `APP_ENV=production` refuses to boot with demo passwords, `localhost` hosts, disabled TLS (`DB_SSL_MODE!=require`), `local_sandbox` payments, `ONDC_ENV=simulator`, or default demo API keys.
2. **Environment-Only RDS Switch**: Switching from local PostgreSQL to Amazon RDS requires zero code changes — set `DATABASE_URL=postgresql+asyncpg://<user>:<password>@<rds-endpoint>:5432/agentic_commerce` and `DB_SSL_MODE=require`.
3. **Backup & Restore Procedures**:
   - **Local Docker PostgreSQL**:
     - Backup: `docker exec agentic-commerce-postgres pg_dump -U agentic_user -Fc agentic_commerce > backup_local.dump`
     - Restore: `docker exec -i agentic-commerce-postgres pg_restore -U agentic_user -d agentic_commerce --clean --if-exists < backup_local.dump`
   - **AWS RDS PostgreSQL 16**:
     - Automated daily snapshots (`backup_retention_period >= 7` days, off-peak IST window `20:00–21:00 UTC`), Point-in-Time Recovery (PITR) to any second within retention window, `storage_encrypted = true`, `deletion_protection = true` in production, and pre-migration manual snapshot before every `alembic upgrade head`.
