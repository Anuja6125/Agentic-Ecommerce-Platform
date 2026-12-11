# Agentic Commerce Platform (India) — Stakeholder Demo Runbook

## 1. Prerequisites
- **Docker Desktop** running (provides PostgreSQL 16 + `pgvector` and Redis 7)
- **Python 3.12+** with `backend/.venv` initialized (`pip install -e ".[dev]"`)
- **Node.js 22+ & npm** with dependencies installed in `frontend/` (`npm install`) and `mobile/` (`npm install`)
- **No production credentials required**: The demo runs with local `.env.example` defaults, deterministic AI/search/voice/vision fallbacks, and local sandbox simulators.

---

## 2. Quick Start (Automated Scripts)

From the repository root:

```powershell
# Start PostgreSQL, Redis, run Alembic migrations + repeatable demo seed,
# build frontend if needed, and launch FastAPI (:8000) + Next.js (:3000)
.\scripts\start-demo.ps1 -KeepAlive
```

- **Web UI**: `http://localhost:3000`
- **Catalog & Hybrid Search**: `http://localhost:3000/catalog`
- **Universal Cart & Checkout**: `http://localhost:3000/checkout`
- **Orders, Tracking & Resolution**: `http://localhost:3000/orders`
- **Watchlist**: `http://localhost:3000/watchlist`
- **ONDC Network Simulator**: `http://localhost:3000/ondc`
- **Ops Governance**: `http://localhost:3000/ops`
- **FastAPI OpenAPI Docs**: `http://127.0.0.1:8000/docs`
- **Health / Readiness**: `http://127.0.0.1:8000/health/ready`

To stop the demo servers:

```powershell
.\scripts\stop-demo.ps1
# Or also stop Docker Postgres & Redis:
.\scripts\stop-demo.ps1 -StopInfra
```

---

## 3. Demo Authentication & Shopper Selection
- **Web & Mobile Demo Auth**: No passwords are required. When a seeded shopper is selected (e.g., `Aarav Sharma` or `Priya Nair`), the client calls `POST /api/v1/auth/demo-login` to obtain a signed HS256 **Demo JWT** (`is_demo_auth=true`, `auth_mode="DEMO_MODE"`).
- **Visual Indicator**:
  - Web header displays `Demo JWT` (with a Sign Out button).
  - Mobile Profile tab displays `Demo JWT Session Active (Non-Production)` with a Sign Out button.
- **Production Boundary**: `AUTH_MODE=demo_jwt` is strictly blocked at startup when `APP_ENV=production`.

---

## 4. End-to-End Stakeholder Demo Journey

1. **AI Shopping Assistant (`/`)**:
   - Verify the header shows `Demo JWT`.
   - Enter a natural-language query (e.g., `"I need running shoes under 5000"`).
   - Confirm product cards render from PostgreSQL.
2. **Hybrid Catalog & Multi-Merchant Add (`/catalog`)**:
   - Search or filter products, inspect `Details` (`normalized_comparison_fields` and multi-merchant offers), and click **Add** on in-stock items.
   - Click **Go to Checkout →**.
3. **Universal Cart, Coupon Optimization & Explicit Checkout (`/checkout`)**:
   - Review merchant-grouped subtotals, GST breakdown, and delivery estimates.
   - Click **Optimize Coupons** / **Apply** to preview deterministic INR savings.
   - Click **Lock Checkout Snapshot**.
   - Check the **explicit user confirmation** checkbox, select **UPI Intent**, and click **Confirm Order**.
   - Click **Verify Capture Webhook** (local signed sandbox webhook) → **Order Confirmed & Created!** appears.
4. **Order Tracking, Cancellation & Sandbox Refund (`/orders/[orderId]`)**:
   - Click **Track & Manage Order →**.
   - Inspect multi-merchant shipments and timeline.
   - Check the cancellation confirmation checkbox and click **Confirm Full Order Cancellation**.
   - Click **Initiate Sandbox Refund** (orders > ₹5,000 require clicking **Human Ops: Approve & Settle Sandbox Refund** per the ₹5,000 governance guardrail).

---

## 5. Resetting Demo Data

```powershell
# Re-apply migrations and idempotently re-seed demo data
.\scripts\reset-demo.ps1

# Or perform a clean schema wipe + re-migrate + re-seed
.\scripts\reset-demo.ps1 -HardResetDatabase
```

---

## 6. Troubleshooting
- **Docker API connection error**: Ensure Docker Desktop is running (`docker desktop start`).
- **Port 8000 or 3000 already in use**: Run `.\scripts\stop-demo.ps1` to free both ports.
- **Health check returns `degraded`**: Check `docker compose ps` to confirm `postgres` and `redis` are `(healthy)`.
- **Logs**: Inspect `.demo-logs/backend.out.log`, `.demo-logs/backend.err.log`, `.demo-logs/frontend.out.log`, and `.demo-logs/frontend.err.log`.
