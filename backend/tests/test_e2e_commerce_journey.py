from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.users.models import User
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
E2E_TEST_DB = "agentic_commerce_e2e_step15_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def e2e_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, E2E_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{E2E_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{E2E_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {E2E_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {E2E_TEST_DB}"))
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
                f"WHERE datname = '{E2E_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {E2E_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def e2e_client(e2e_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(app_env="test", log_level="WARNING", database_url=e2e_db_url)
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


@pytest.mark.asyncio
async def test_complete_cross_app_commerce_journey_and_isolation(
    e2e_client: AsyncClient,
    e2e_db_url: str,
) -> None:
    """Verify full Steps 1-11 journey across simulated web and mobile clients."""
    # Fetch two distinct seeded users
    engine = create_async_engine(e2e_db_url)
    async with AsyncSession(engine) as session:
        users = (
            await session.execute(select(User).order_by(User.created_at.asc()))
        ).scalars().all()
        assert len(users) >= 2
        shopper_id = str(users[0].id)
        other_user_id = str(users[1].id)
    await engine.dispose()

    session_id = str(uuid.uuid4())

    # 1. Natural language discovery & comparison
    chat_res = await e2e_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": shopper_id,
            "session_id": session_id,
            "message": "Show me running shoes under 5000",
            "language": "en",
        },
    )
    assert chat_res.status_code == 200
    chat_body = chat_res.json()
    assert chat_body["execution_status"] == "COMPLETED"
    assert len(chat_body["products"]) >= 1

    # 2. Catalog search + product detail + comparison fields
    search_res = await e2e_client.get(
        "/api/v1/catalog/search", params={"q": "shoes", "in_stock": "true", "limit": 20}
    )
    assert search_res.status_code == 200
    items = search_res.json()["items"]
    assert len(items) >= 2

    in_stock_offers: list[tuple[str, str, str, str]] = []
    seen_merchants: set[str] = set()
    for item in items:
        det_res = await e2e_client.get(f"/api/v1/catalog/products/{item['product_id']}")
        assert det_res.status_code == 200
        det = det_res.json()
        assert isinstance(det["normalized_comparison_fields"], dict)
        for offer in det["offers"]:
            if offer["in_stock"] and offer["merchant_id"] not in seen_merchants:
                seen_merchants.add(offer["merchant_id"])
                in_stock_offers.append(
                    (
                        item["product_id"],
                        offer["merchant_id"],
                        offer["variant_id"],
                        offer["selling_price"],
                    )
                )
                break
        if len(in_stock_offers) >= 2:
            break

    assert len(in_stock_offers) >= 2, "Expected offers from at least 2 distinct merchants"

    # 3. Clear active cart items if seeded, then add from 2 merchants (Web + Mobile)
    existing_cart = await e2e_client.get(f"/api/v1/cart/{shopper_id}")
    if existing_cart.status_code == 200:
        for old_item in existing_cart.json().get("items", []):
            await e2e_client.delete(
                f"/api/v1/cart/items/{old_item['id']}",
                params={"user_id": shopper_id},
            )

    # Web client adds Merchant A
    add_a = await e2e_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": shopper_id,
            "merchant_id": in_stock_offers[0][1],
            "product_variant_id": in_stock_offers[0][2],
            "quantity": 1,
        },
    )
    assert add_a.status_code in (200, 201)

    # Mobile client adds Merchant B
    add_b = await e2e_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": shopper_id,
            "merchant_id": in_stock_offers[1][1],
            "product_variant_id": in_stock_offers[1][2],
            "quantity": 1,
        },
    )
    assert add_b.status_code in (200, 201)

    # 4. Validate universal cart & coupon optimization identically from both Web & Mobile calls
    val_res = await e2e_client.post(
        "/api/v1/checkout/validate",
        json={"user_id": shopper_id, "auto_optimize_coupons": True},
    )
    assert val_res.status_code == 200
    val_body = val_res.json()
    assert val_body["valid"] is True
    assert len(val_body["merchant_groups"]) >= 2

    opt_res = await e2e_client.post(
        f"/api/v1/cart/{shopper_id}/coupons/optimize",
        json={"coupon_codes": ["WELCOME10"], "auto_optimize": True},
    )
    assert opt_res.status_code == 200
    assert Decimal(opt_res.json()["optimized_payable_inr"]) <= Decimal(
        opt_res.json()["original_payable_inr"]
    )

    # 5. Create immutable checkout snapshot with idempotency + cross-user denial check
    chk_key = f"e2e-chk-{uuid.uuid4()}"
    s1 = await e2e_client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": shopper_id,
            "auto_optimize_coupons": True,
            "idempotency_key": chk_key,
        },
    )
    assert s1.status_code == 201
    checkout = s1.json()
    checkout_id = checkout["checkout_id"]

    # Idempotent replay creates zero duplicate checkout snapshots
    s2 = await e2e_client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": shopper_id,
            "auto_optimize_coupons": True,
            "idempotency_key": chk_key,
        },
    )
    assert s2.status_code == 201
    assert s2.json()["checkout_id"] == checkout_id

    # Cross-user ownership denial on checkout session
    denied_chk = await e2e_client.get(
        f"/api/v1/checkout/sessions/{checkout_id}",
        params={"user_id": other_user_id},
    )
    assert denied_chk.status_code == 403
    assert denied_chk.json()["error_code"] == "CHECKOUT_OWNERSHIP_DENIED"

    # 6. Guardrail blocks LLM / unconfirmed payment initiation
    blocked_upi = await e2e_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": shopper_id,
            "checkout_id": checkout_id,
            "idempotency_key": f"blk-{uuid.uuid4()}",
            "provider": "local_sandbox",
            "upi_app": "GPAY",
            "expected_amount_inr": checkout["total_amount"],
            "explicit_user_confirmation": False,
            "confirmation_actor": "AGENT",
        },
    )
    assert blocked_upi.status_code == 422

    # 7. Explicit USER confirmation initiates UPI Intent
    upi_res = await e2e_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": shopper_id,
            "checkout_id": checkout_id,
            "idempotency_key": f"upi-{uuid.uuid4()}",
            "provider": "local_sandbox",
            "upi_app": "GPAY",
            "expected_amount_inr": checkout["total_amount"],
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert upi_res.status_code == 201
    pay_ref = upi_res.json()["payment_reference"]

    # Cross-user denial on payment status
    denied_pay = await e2e_client.get(
        f"/api/v1/payments/sandbox/status/{pay_ref}",
        params={"user_id": other_user_id},
    )
    assert denied_pay.status_code == 403
    assert denied_pay.json()["error_code"] == "PAYMENT_OWNERSHIP_DENIED"

    # Client redirect alone does NOT capture payment
    ret_res = await e2e_client.post(
        f"/api/v1/payments/upi/{pay_ref}/return",
        json={"user_id": shopper_id, "client_reported_status": "SUCCESS"},
    )
    assert ret_res.status_code == 200
    assert ret_res.json()["client_redirect_trusted"] is False
    assert ret_res.json()["internal_payment_status"] == "PENDING"

    # 8. Verified webhook captures payment and creates exactly ONE multi-merchant order
    wh_id = f"e2e-wh-{uuid.uuid4()}"
    wh1 = await e2e_client.post(
        f"/api/v1/payments/upi/{pay_ref}/simulate-webhook",
        params={"user_id": shopper_id, "event_type": "payment.captured", "event_id": wh_id},
    )
    assert wh1.status_code == 200
    assert wh1.json()["payment_status"] == "CAPTURED"
    order_id = wh1.json()["order_id"]
    assert order_id is not None

    # Replay produces zero duplicate orders
    wh2 = await e2e_client.post(
        f"/api/v1/payments/upi/{pay_ref}/simulate-webhook",
        params={"user_id": shopper_id, "event_type": "payment.captured", "event_id": wh_id},
    )
    assert wh2.status_code == 200
    assert wh2.json()["duplicate_event"] is True
    assert wh2.json()["order_id"] == order_id

    # Cross-app order & tracking check + cross-user denial
    denied_ord = await e2e_client.get(
        f"/api/v1/orders/{order_id}", params={"user_id": other_user_id}
    )
    assert denied_ord.status_code == 403

    trk = await e2e_client.get(
        f"/api/v1/orders/{order_id}/tracking", params={"user_id": shopper_id}
    )
    assert trk.status_code == 200
    trk_data = trk.json()
    assert len(trk_data["shipments"]) >= 2
    assert trk_data["shipments"][0]["id"] is not None

    # 9. Post-purchase lifecycle: cancel order & initiate explicit refund
    cancel_res = await e2e_client.post(
        f"/api/v1/orders/{order_id}/cancel",
        json={
            "user_id": shopper_id,
            "reason": "Cross-app verification cancellation",
            "idempotency_key": f"e2e-canc-{uuid.uuid4()}",
        },
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["order_status"] == "CANCELLED"
    assert cancel_res.json()["payment_refunded"] is False

    refund_res = await e2e_client.post(
        f"/api/v1/orders/{order_id}/refunds",
        json={
            "user_id": shopper_id,
            "reason": "Cross-app refund settlement",
            "idempotency_key": f"e2e-rf-{uuid.uuid4()}",
            "auto_dispatch_sandbox": True,
            "simulate_outcome": "SUCCEEDED",
        },
    )
    assert refund_res.status_code == 201
    refund_body = refund_res.json()
    if refund_body["requires_human_approval"]:
        assert refund_body["status"] == "REQUESTED"
        approve_res = await e2e_client.post(
            f"/api/v1/refunds/{refund_body['id']}/approve",
            json={
                "approver_id": "ops-finance-lead",
                "approved": True,
                "notes": "Approved high-value E2E refund",
                "auto_dispatch_sandbox": True,
                "simulate_outcome": "SUCCEEDED",
            },
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "SUCCEEDED"
    else:
        assert refund_body["status"] == "SUCCEEDED"

    # 10. Preferences & Watchlist cross-app persistence
    pref_res = await e2e_client.patch(
        f"/api/v1/users/{shopper_id}/preferences",
        json={"shoe_size": "9", "preferred_brands": ["Nike"]},
    )
    assert pref_res.status_code == 200
    user_res = await e2e_client.get(f"/api/v1/users/{shopper_id}")
    assert user_res.status_code == 200
    assert user_res.json()["preferences"]["shoe_size"] == "9"

    watch_res = await e2e_client.post(
        "/api/v1/watchdog/rules",
        json={
            "user_id": shopper_id,
            "product_id": in_stock_offers[0][0],
            "product_variant_id": in_stock_offers[0][2],
            "merchant_id": in_stock_offers[0][1],
            "rule_type": "PRICE_DROP",
            "target_price": "999.00",
        },
    )
    assert watch_res.status_code == 201
    watch_list = await e2e_client.get(
        "/api/v1/watchdog/rules", params={"user_id": shopper_id}
    )
    assert watch_list.status_code == 200
    assert any(r["id"] == watch_res.json()["id"] for r in watch_list.json())
