# Agentic Commerce Platform (India) — MVP Release Readiness Report

## 1. Release Scope & Status
The platform is packaged and verified for **local/sandbox stakeholder demonstrations** across FastAPI (`backend/`), Next.js (`frontend/`), Expo React Native (`mobile/`), PostgreSQL 16 + `pgvector`, and Redis 7.

---

## 2. Verification Summary

| Suite / Check | Command | Result |
|---|---|---|
| Backend Lint | `.\.venv\Scripts\ruff.exe check app tests` | `All checks passed!` (0 errors) |
| Backend Full Suite | `$env:RUN_INFRA_TESTS='1'; .\.venv\Scripts\pytest.exe -v` | `77 passed` (0 failed, 0 skipped) |
| Web TypeScript | `npm run typecheck` (`frontend/`) | 0 errors |
| Web Unit/Integration | `npm test` (`frontend/`) | `16 passed` |
| Web Production Build | `npm run build` (`frontend/`) | `11/11` routes built cleanly |
| Mobile TypeScript | `npm run typecheck` (`mobile/`) | 0 errors |
| Mobile Unit/Integration | `npm test` (`mobile/`) | `9 passed` |
| Mobile Android Bundle | `npm run export:android` (`mobile/`) | 991 modules bundled (`dist-android`) |
| Browser E2E Journey | Headless Chrome CDP (`browser_e2e.py`) | Passed across `/`, `/catalog`, `/checkout`, `/orders/[id]` |

---

## 3. Dependency Audit Findings

### Backend (`backend/` — `pip-audit`)
- **Total audited**: 124 Python packages.
- **Runtime dependencies**: **0 vulnerabilities** (`fastapi`, `uvicorn`, `sqlalchemy`, `alembic`, `asyncpg`, `pgvector`, `redis`, `langgraph`, `litellm`, `httpx`, `pyjwt`, etc. are clean).
- **Dev-only finding**: `pytest 8.4.2` (`PYSEC-2026-1845` / `CVE-2025-71176`, UNIX `/tmp` directory handling; fixed in `pytest 9.0.3`, a SemVer-major upgrade). **Impact**: Dev/test runner only; not shipped in production runtime.

### Web (`frontend/` — `npm audit`)
- **5 vulnerabilities** (2 moderate, 1 high, 2 critical):
  - `vitest` / `tinypool` / `@vitest/mocker` (2 moderate, 2 critical): Dev/test-only dependencies; fix requires SemVer-major `vitest@5.1.2`.
  - `postcss` via `next@15` (1 high, 1 moderate): Build-time CSS processing; fix requires SemVer-major `next@16.5.1`.
- **Decision**: Major-version upgrades (`next@16`, `vitest@5`) were intentionally deferred per demo stability constraints.

### Mobile (`mobile/` — `npm audit`)
- **46 vulnerabilities** (36 moderate, 7 high, 3 critical):
  - Concentrated in Expo SDK 52 / React Native CLI / Vitest transitive tooling (`@expo/cli`, `tar`, `@xmldom/xmldom`, `uuid`, `tinypool`, `query-string`).
- **Decision**: Non-breaking `npm audit fix` was executed; remaining findings are locked by Expo SDK 52 (`expo@58.1.2` / `react-native@0.89.0` major upgrades deferred to avoid destabilizing the Expo bundle).

---

## 4. Simulator Boundaries & Unverified Items
- **Local Simulators Active**:
  - **Payments**: `local_sandbox` UPI Intent/Collect and signed webhook simulator (`PAYMENT_SANDBOX_ENABLED=true`, `auto_order_payment_auth_enabled=false`, `upi_autopay_enabled=false`).
  - **Logistics & ONDC**: Local shipment tracking simulator, reverse-pickup simulator, and local Beckn/IGM simulators (`ONDC_ENV=simulator`).
  - **AI / Search / Voice / Vision / Messaging**: Deterministic local fallbacks when external API keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `SARVAM_API_KEY`, etc.) are unset.
- **Mobile Emulator / Device Check**: `adb devices` showed zero connected physical devices or running Android emulators; mobile verification covers TypeScript, Vitest (`9 passed`), and Android Hermes bundle export (`dist-android`, 991 modules), not live interactive gestures on a booted emulator.
- **Production Auth**: `AUTH_MODE=demo_jwt` is strictly for local demo; production requires `AUTH_MODE=oidc_jwt` (e.g., AWS Cognito) and rotated secrets.
