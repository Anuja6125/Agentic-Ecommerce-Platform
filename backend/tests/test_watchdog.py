from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.base import utc_now
from app.db.seed import seed_database
from app.domains.catalog.models import Inventory, ProductPrice, ProductVariant
from app.domains.operations.models import Notification, PriceAlert
from app.domains.orders.models import Order
from app.domains.watchdog.models import WatchdogPollRun
from app.main import create_app
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY, invoke_mcp_tool
from app.modules.watchdog.schemas import WatchdogPollRequest
from app.modules.watchdog.service import PriceRestockWatchdogService

BACKEND_DIR = Path(__file__).resolve().parents[1]
WATCHDOG_TEST_DB = "agentic_commerce_watchdog_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def watchdog_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, WATCHDOG_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(
                text(f"SELECT 1 FROM pg_database WHERE datname = '{WATCHDOG_TEST_DB}'")
            )
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{WATCHDOG_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {WATCHDOG_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {WATCHDOG_TEST_DB}"))
    await admin_engine.dispose()

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Alembic upgrade failed:\n{res.stdout}\n{res.stderr}"

    engine = create_async_engine(test_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await seed_database(session)
    await engine.dispose()

    yield test_url

    cleanup_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with cleanup_engine.connect() as conn:
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{WATCHDOG_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {WATCHDOG_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def wd_client(watchdog_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=watchdog_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        watchdog_max_rules_per_user=5,
        auto_order_payment_auth_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def wd_db(watchdog_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(watchdog_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _create_user(client: AsyncClient) -> str:
    sfx = uuid.uuid4().hex[:8]
    digits = str(uuid.uuid4().int)[:8]
    r = await client.post(
        "/api/v1/users",
        json={
            "full_name": f"Watcher {sfx}",
            "email": f"watch.{sfx}@example.in",
            "phone": f"+9193{digits}",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _pick_offer(
    db: AsyncSession, offset: int = 0
) -> tuple[ProductPrice, ProductVariant, Inventory]:
    prices = list(
        (
            await db.execute(
                select(ProductPrice)
                .where(ProductPrice.is_active.is_(True))
                .order_by(ProductPrice.id.asc())
                .offset(offset)
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    for p in prices:
        v = await db.get(ProductVariant, p.product_variant_id)
        inv = (
            await db.execute(
                select(Inventory).where(
                    Inventory.product_variant_id == p.product_variant_id,
                    Inventory.merchant_id == p.merchant_id,
                )
            )
        ).scalar_one_or_none()
        if v is not None and inv is not None:
            return p, v, inv
    raise AssertionError("No seeded offer found")


@pytest.mark.asyncio
async def test_1_2_3_4_5_price_drop_restock_dedup_pause_expiry_and_ownership(
    wd_client: AsyncClient,
    wd_db: AsyncSession,
) -> None:
    user_a = await _create_user(wd_client)
    user_b = await _create_user(wd_client)
    p1, v1, _inv1 = await _pick_offer(wd_db, offset=0)
    p2, v2, inv2 = await _pick_offer(wd_db, offset=15)

    # 1. Create price-drop rule with target below current price (should NOT trigger yet)
    orig_price = p1.selling_price
    target = orig_price - Decimal("100.00")
    cr = await wd_client.post(
        "/api/v1/watchdog/rules",
        json={
            "user_id": user_a,
            "product_id": str(v1.product_id),
            "product_variant_id": str(v1.id),
            "merchant_id": str(p1.merchant_id),
            "rule_type": "PRICE_DROP",
            "target_price": str(target),
            "notification_channels": ["IN_APP", "WHATSAPP"],
        },
    )
    assert cr.status_code == 201, cr.text
    rule_id = cr.json()["id"]

    # Duplicate rule prevention
    dup = await wd_client.post(
        "/api/v1/watchdog/rules",
        json={
            "user_id": user_a,
            "product_id": str(v1.product_id),
            "product_variant_id": str(v1.id),
            "merchant_id": str(p1.merchant_id),
            "rule_type": "PRICE_DROP",
            "target_price": str(target),
        },
    )
    assert dup.status_code == 409

    # Ownership check: user_b denied access/modification
    assert (
        await wd_client.get(f"/api/v1/watchdog/rules/{rule_id}", params={"user_id": user_b})
    ).status_code == 403
    assert (
        await wd_client.post(f"/api/v1/watchdog/rules/{rule_id}/pause", json={"user_id": user_b})
    ).status_code == 403

    # Poll above target -> 0 alerts triggered
    poll0 = await wd_client.post("/api/v1/watchdog/poll")
    assert poll0.status_code == 200
    assert poll0.json()["alerts_triggered"] == 0

    # Simulate price drop crossing exact boundary (== target_price)
    p1.selling_price = target
    await wd_db.commit()
    try:
        # Without PRICE_ALERTS_WHATSAPP consent, ONLY IN_APP notification should be sent
        poll1 = await wd_client.post("/api/v1/watchdog/poll")
        assert poll1.status_code == 200
        assert poll1.json()["alerts_triggered"] == 1

        notifs1 = (
            await wd_client.get("/api/v1/watchdog/notifications", params={"user_id": user_a})
        ).json()
        assert len(notifs1) == 1
        assert notifs1[0]["channel"] == "IN_APP"
        assert notifs1[0]["notification_type"] == "PRICE_DROP_ALERT"

        # Repeated polling (even after resuming at same unchanged price) -> ZERO duplicate alerts!
        await wd_client.post(f"/api/v1/watchdog/rules/{rule_id}/resume", json={"user_id": user_a})
        poll2 = await wd_client.post("/api/v1/watchdog/poll")
        assert poll2.json()["alerts_triggered"] == 0
        notifs2 = (
            await wd_client.get("/api/v1/watchdog/notifications", params={"user_id": user_a})
        ).json()
        assert len(notifs2) == 1

        # Grant DPDP PRICE_ALERTS_WHATSAPP consent and drop price further -> both IN_APP + WHATSAPP
        c_ok = await wd_client.post(
            "/api/v1/watchdog/consent",
            json={"user_id": user_a, "granted": True, "source_channel": "web"},
        )
        assert c_ok.status_code == 200 and c_ok.json()["granted"] is True
        p1.selling_price = target - Decimal("50.00")
        await wd_db.commit()
        poll3 = await wd_client.post("/api/v1/watchdog/poll")
        assert poll3.json()["alerts_triggered"] == 1
        notifs3 = (
            await wd_client.get("/api/v1/watchdog/notifications", params={"user_id": user_a})
        ).json()
        channels_seen = {n["channel"] for n in notifs3}
        assert channels_seen == {"IN_APP", "WHATSAPP"}
    finally:
        p1.selling_price = orig_price
        await wd_db.commit()

    # 2. Restock transition detection (unavailable -> available) + pause blocks trigger
    orig_stock = inv2.stock_quantity
    inv2.stock_quantity = 0
    await wd_db.commit()
    try:
        rc = await wd_client.post(
            "/api/v1/watchdog/rules",
            json={
                "user_id": user_a,
                "product_id": str(v2.product_id),
                "product_variant_id": str(v2.id),
                "merchant_id": str(p2.merchant_id),
                "rule_type": "RESTOCK",
                "notification_channels": ["IN_APP"],
            },
        )
        assert rc.status_code == 201, rc.text
        restock_id = rc.json()["id"]
        assert rc.json()["last_in_stock"] is False

        # Pause rule -> bring stock back -> poll MUST NOT trigger while paused
        await wd_client.post(f"/api/v1/watchdog/rules/{restock_id}/pause", json={"user_id": user_a})
        inv2.stock_quantity = 12
        await wd_db.commit()
        poll_paused = await wd_client.post("/api/v1/watchdog/poll")
        assert poll_paused.json()["alerts_triggered"] == 0

        # Resume rule -> poll detects False -> True transition and fires EXACTLY 1 restock alert!
        await wd_client.post(
            f"/api/v1/watchdog/rules/{restock_id}/resume", json={"user_id": user_a}
        )
        poll_rs = await wd_client.post("/api/v1/watchdog/poll")
        assert poll_rs.json()["alerts_triggered"] == 1

        # Re-polling while still in stock -> ZERO duplicate restock alerts
        await wd_client.post(
            f"/api/v1/watchdog/rules/{restock_id}/resume", json={"user_id": user_a}
        )
        poll_rs2 = await wd_client.post("/api/v1/watchdog/poll")
        assert poll_rs2.json()["alerts_triggered"] == 0

        # Rule expiry transition
        exp_row = await wd_db.get(PriceAlert, uuid.UUID(restock_id))
        assert exp_row is not None
        exp_row.expires_at = utc_now() - timedelta(minutes=5)
        await wd_db.commit()
        await wd_client.post("/api/v1/watchdog/poll")
        exp_check = await wd_client.get(
            f"/api/v1/watchdog/rules/{restock_id}", params={"user_id": user_a}
        )
        assert exp_check.json()["status"] == "EXPIRED"
    finally:
        inv2.stock_quantity = orig_stock
        await wd_db.commit()


@pytest.mark.asyncio
async def test_6_7_concurrent_workers_retry_and_restart_recovery(
    wd_client: AsyncClient,
    wd_db: AsyncSession,
    watchdog_test_db_url: str,
) -> None:
    user_a = await _create_user(wd_client)
    p1, v1, _inv = await _pick_offer(wd_db, offset=30)

    # Create active price-drop rule already meeting threshold
    cr = await wd_client.post(
        "/api/v1/watchdog/rules",
        json={
            "user_id": user_a,
            "product_id": str(v1.product_id),
            "product_variant_id": str(v1.id),
            "merchant_id": str(p1.merchant_id),
            "rule_type": "PRICE_DROP",
            "target_price": str(p1.selling_price + Decimal("10.00")),
            "notification_channels": ["IN_APP"],
        },
    )
    assert cr.status_code == 201
    rule_id = uuid.UUID(cr.json()["id"])

    # 7a. Simulate transient error -> retry_count increments, lock released, recoverable!
    svc = PriceRestockWatchdogService()
    err_run = await svc.run_poll_cycle(
        wd_db,
        WatchdogPollRequest(worker_id="worker-retry", trigger_source="MANUAL"),
        simulate_error_rule_id=rule_id,
    )
    assert err_run.errors_count == 1
    row_after_err = await wd_db.get(PriceAlert, rule_id)
    assert row_after_err is not None
    assert row_after_err.retry_count == 1
    assert row_after_err.locked_until is None

    # 7b. Simulate crashed worker leaving stale expired lease + stale RUNNING poll run
    row_after_err.locked_by_worker = "crashed-worker-99"
    row_after_err.locked_until = utc_now() - timedelta(minutes=2)
    wd_db.add(
        WatchdogPollRun(
            worker_id="crashed-worker-99",
            trigger_source="SCHEDULER",
            status="RUNNING",
            started_at=utc_now() - timedelta(minutes=5),
        )
    )
    await wd_db.commit()

    restart_res = await wd_client.post("/api/v1/watchdog/worker/restart")
    assert restart_res.status_code == 200
    assert restart_res.json()["recovered_stale_locks"] >= 1

    # 6. Concurrent workers racing on the recovered rule -> SKIP LOCKED triggers EXACTLY ONCE!
    eng = create_async_engine(watchdog_test_db_url)

    async def _worker_poll(wname: str) -> int:
        async with AsyncSession(eng, expire_on_commit=False) as s:
            r = await PriceRestockWatchdogService().run_poll_cycle(
                s, WatchdogPollRequest(worker_id=wname, trigger_source="SCHEDULER")
            )
            return r.alerts_triggered

    t1, t2 = await asyncio.gather(_worker_poll("conc-w1"), _worker_poll("conc-w2"))
    await eng.dispose()
    assert t1 + t2 == 1

    notif_cnt = (
        await wd_db.execute(
            select(func.count(Notification.id)).where(
                Notification.user_id == uuid.UUID(user_a),
                Notification.reference_id == str(rule_id),
            )
        )
    ).scalar_one()
    assert notif_cnt == 1


@pytest.mark.asyncio
async def test_8_9_10_auto_order_guardrails_langgraph_agent_and_mcp_tools(
    wd_client: AsyncClient,
    wd_db: AsyncSession,
) -> None:
    user_a = await _create_user(wd_client)
    p1, v1, _inv = await _pick_offer(wd_db, offset=45)

    # Ordinary price alert (auto_order_enabled=False)
    r_ord = await wd_client.post(
        "/api/v1/watchdog/rules",
        json={
            "user_id": user_a,
            "product_id": str(v1.product_id),
            "product_variant_id": str(v1.id),
            "merchant_id": str(p1.merchant_id),
            "rule_type": "PRICE_DROP",
            "target_price": str(p1.selling_price),
        },
    )
    assert r_ord.status_code == 201
    ord_rule_id = r_ord.json()["id"]

    orders_before = (await wd_db.execute(select(func.count()).select_from(Order))).scalar_one()

    # Auto-order attempt on ordinary alert MUST be blocked (422 GUARDRAIL_VIOLATION)
    blk1 = await wd_client.post(
        f"/api/v1/watchdog/rules/{ord_rule_id}/auto-order/evaluate",
        json={"user_id": user_a, "actor_type": "WATCHDOG_WORKER"},
    )
    assert blk1.status_code == 422
    assert blk1.json()["details"]["blocked_reason_code"] == "AUTO_ORDER_NOT_AUTHORIZED"

    # Even with explicit pre-auth + spend cap, disabled payment auth rail blocks auto-order!
    upd = await wd_client.patch(
        f"/api/v1/watchdog/rules/{ord_rule_id}",
        json={
            "user_id": user_a,
            "auto_order_enabled": True,
            "auto_order_consent_confirmed": True,
            "auto_order_max_inr": str(p1.selling_price + Decimal("500.00")),
            "auto_order_payment_auth_ref": "MANDATE-DEMO-01",
        },
    )
    assert upd.status_code == 200
    blk2 = await wd_client.post(
        f"/api/v1/watchdog/rules/{ord_rule_id}/auto-order/evaluate",
        json={"user_id": user_a, "actor_type": "USER", "explicit_checkout_confirmation": True},
    )
    assert blk2.status_code == 422
    assert blk2.json()["details"]["blocked_reason_code"] == "AUTO_ORDER_PAYMENT_AUTH_UNAVAILABLE"

    orders_after = (await wd_db.execute(select(func.count()).select_from(Order))).scalar_one()
    assert orders_after == orders_before

    # LangGraph Price Watchdog agent responds with advisory recommendation (never buys)
    chat = await wd_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": user_a,
            "session_id": str(uuid.uuid4()),
            "message": "Check my price alert watchlist and tell me should I buy now",
            "language": "en",
        },
    )
    assert chat.status_code == 200, chat.text
    assert chat.json()["intent"] == "WATCHDOG"
    assert chat.json()["agent"] == "price_watchdog"

    # MCP tools strictly typed & read-only recommendations work cleanly
    assert MCP_TOOL_REGISTRY["list_watch_rules"].mutating is False
    assert MCP_TOOL_REGISTRY["get_price_history"].mutating is False
    assert MCP_TOOL_REGISTRY["summarize_watchdog_recommendation"].mutating is False
    hist_out, _ = await invoke_mcp_tool(
        wd_db, "get_price_history", {"product_id": str(v1.product_id)}
    )
    assert hist_out["product_id"] == str(v1.product_id)
    assert "advisory only" in hist_out["advisory_only_notice"].lower()

    # Watchdog status endpoint discloses local scheduler & auto-order disabled state
    st = await wd_client.get("/api/v1/watchdog/status")
    assert st.status_code == 200
    assert st.json()["auto_order_payment_auth_enabled"] is False
