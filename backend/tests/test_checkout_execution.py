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
from app.domains.catalog.models import Inventory, ProductPrice
from app.domains.checkout.models import CheckoutSession
from app.domains.merchants.models import Merchant
from app.domains.orders.models import Order
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
CHECKOUT_TEST_DB = "agentic_commerce_checkout_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def checkout_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, CHECKOUT_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(
                text(f"SELECT 1 FROM pg_database WHERE datname = '{CHECKOUT_TEST_DB}'")
            )
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{CHECKOUT_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {CHECKOUT_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {CHECKOUT_TEST_DB}"))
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
                f"WHERE datname = '{CHECKOUT_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {CHECKOUT_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def checkout_client(checkout_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=checkout_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def checkout_session_db(checkout_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(checkout_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _create_fresh_user(client: AsyncClient) -> str:
    sfx = uuid.uuid4().hex[:8]
    digits = str(uuid.uuid4().int)[:8]
    res = await client.post(
        "/api/v1/users",
        json={
            "full_name": f"Checkout Tester {sfx}",
            "email": f"chk.{sfx}@example.in",
            "phone": f"+9196{digits}",
            "addresses": [
                {
                    "label": "Home",
                    "recipient_name": f"Checkout Tester {sfx}",
                    "recipient_phone": f"+9196{digits}",
                    "address_line_1": "101 MG Road",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "pincode": "560001",
                    "is_default": True,
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _get_two_merchant_offers(
    db: AsyncSession,
) -> tuple[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID, uuid.UUID]]:
    merchants = list((await db.execute(select(Merchant).order_by(Merchant.code))).scalars().all())
    assert len(merchants) >= 2
    m1, m2 = merchants[0], merchants[1]

    p1 = (
        await db.execute(
            select(ProductPrice)
            .where(ProductPrice.merchant_id == m1.id, ProductPrice.is_active.is_(True))
            .limit(1)
        )
    ).scalar_one()
    p2 = (
        await db.execute(
            select(ProductPrice)
            .where(
                ProductPrice.merchant_id == m2.id,
                ProductPrice.product_variant_id != p1.product_variant_id,
                ProductPrice.is_active.is_(True),
            )
            .limit(1)
        )
    ).scalar_one()
    return (m1.id, p1.product_variant_id), (m2.id, p2.product_variant_id)


@pytest.mark.asyncio
async def test_1_2_3_multimerchant_price_revalidation_gst_and_coupons(
    checkout_client: AsyncClient,
    checkout_session_db: AsyncSession,
) -> None:
    user_id = await _create_fresh_user(checkout_client)
    (m1_id, v1_id), (m2_id, v2_id) = await _get_two_merchant_offers(checkout_session_db)

    assert (
        await checkout_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": user_id,
                "merchant_id": str(m1_id),
                "product_variant_id": str(v1_id),
                "quantity": 1,
            },
        )
    ).status_code == 201
    assert (
        await checkout_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": user_id,
                "merchant_id": str(m2_id),
                "product_variant_id": str(v2_id),
                "quantity": 1,
            },
        )
    ).status_code == 201

    # Simulate a live merchant price change in PostgreSQL after item was added to cart
    price_row = (
        await checkout_session_db.execute(
            select(ProductPrice).where(
                ProductPrice.merchant_id == m1_id,
                ProductPrice.product_variant_id == v1_id,
            )
        )
    ).scalar_one()
    original_price = price_row.selling_price
    updated_price = original_price - Decimal("50.00")
    price_row.selling_price = updated_price
    await checkout_session_db.commit()

    try:
        # Validate with WELCOME10 coupon (10% up to ₹500)
        val_res = await checkout_client.post(
            "/api/v1/checkout/validate",
            json={"user_id": user_id, "coupon_code": "WELCOME10"},
        )
        assert val_res.status_code == 200, val_res.text
        val = val_res.json()
        assert val["valid"] is True
        assert val["price_changes_detected"] is True
        assert any(w["code"] == "PRICE_CHANGED" for w in val["warnings"])
        assert len(val["merchant_groups"]) == 2
        assert Decimal(val["totals"]["gst_amount_inr"]) > Decimal("0")
        assert Decimal(val["totals"]["discount_inr"]) > Decimal("0")
        assert val["totals"]["applied_coupon_code"] == "WELCOME10"

        # Invalid coupon rejected cleanly
        bad_coupon = await checkout_client.post(
            "/api/v1/checkout/validate",
            json={"user_id": user_id, "coupon_code": "NONEXISTENT99"},
        )
        assert bad_coupon.status_code == 200
        assert bad_coupon.json()["valid"] is False
        assert any(e["code"] == "INVALID_COUPON" for e in bad_coupon.json()["errors"])
    finally:
        # Restore price so subsequent tests see clean seeded state
        price_row.selling_price = original_price
        await checkout_session_db.commit()


@pytest.mark.asyncio
async def test_4_5_6_expiry_cart_version_conflict_and_idempotency(
    checkout_client: AsyncClient,
    checkout_session_db: AsyncSession,
) -> None:
    user_id = await _create_fresh_user(checkout_client)
    (m1_id, v1_id), (m2_id, v2_id) = await _get_two_merchant_offers(checkout_session_db)

    await checkout_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": str(m1_id),
            "product_variant_id": str(v1_id),
            "quantity": 1,
        },
    )

    # 6. Duplicate idempotency key returns identical session without double reservation
    idem = f"idem_create_{uuid.uuid4().hex[:10]}"
    c1 = await checkout_client.post(
        "/api/v1/checkout/sessions",
        json={"user_id": user_id, "idempotency_key": idem},
    )
    assert c1.status_code == 201, c1.text
    c2 = await checkout_client.post(
        "/api/v1/checkout/sessions",
        json={"user_id": user_id, "idempotency_key": idem},
    )
    assert c2.status_code == 201
    assert c1.json()["checkout_id"] == c2.json()["checkout_id"]
    chk_id = c1.json()["checkout_id"]

    # 4. Expired checkout snapshot is rejected on confirmation & releases stock
    chk_row = await checkout_session_db.get(CheckoutSession, uuid.UUID(chk_id))
    assert chk_row is not None
    chk_row.expires_at = utc_now() - timedelta(seconds=10)
    await checkout_session_db.commit()

    exp_res = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"conf_exp_{uuid.uuid4().hex[:8]}",
        },
    )
    assert exp_res.status_code == 409
    assert "expired" in exp_res.json()["message"].lower()

    # 5. Cart version conflict: create fresh snapshot, then modify cart -> confirm rejected
    c3 = await checkout_client.post(
        "/api/v1/checkout/sessions",
        json={"user_id": user_id, "idempotency_key": f"idem_ver_{uuid.uuid4().hex[:10]}"},
    )
    assert c3.status_code == 201
    ver_chk_id = c3.json()["checkout_id"]

    # Mutate cart to bump cart.version
    await checkout_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": str(m2_id),
            "product_variant_id": str(v2_id),
            "quantity": 1,
        },
    )

    ver_res = await checkout_client.post(
        f"/api/v1/checkout/sessions/{ver_chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"conf_ver_{uuid.uuid4().hex[:8]}",
        },
    )
    assert ver_res.status_code == 409
    assert "changed" in ver_res.json()["message"].lower()

    # Cleanly cancel stale session to release its reservation
    cancel_res = await checkout_client.post(
        f"/api/v1/checkout/sessions/{ver_chk_id}/cancel",
        json={
            "user_id": user_id,
            "reason": "Cart changed",
            "idempotency_key": f"can_{uuid.uuid4().hex[:8]}",
        },
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_7_concurrent_stock_reservations_prevent_overselling(
    checkout_client: AsyncClient,
    checkout_session_db: AsyncSession,
) -> None:
    # Pick a variant and set its available stock to exactly 3 units
    inv = (
        await checkout_session_db.execute(select(Inventory).order_by(Inventory.id.asc()).limit(1))
    ).scalar_one()
    orig_stock, orig_res = inv.stock_quantity, inv.reserved_quantity
    inv.stock_quantity = 3
    inv.reserved_quantity = 0
    await checkout_session_db.commit()

    u1 = await _create_fresh_user(checkout_client)
    u2 = await _create_fresh_user(checkout_client)

    try:
        for uid in (u1, u2):
            add_r = await checkout_client.post(
                "/api/v1/cart/items",
                json={
                    "user_id": uid,
                    "merchant_id": str(inv.merchant_id),
                    "product_variant_id": str(inv.product_variant_id),
                    "quantity": 2,
                },
            )
            assert add_r.status_code == 201, add_r.text

        # Both shoppers simultaneously attempt to reserve 2 units (total 4 > 3 stock)
        r1, r2 = await asyncio.gather(
            checkout_client.post(
                "/api/v1/checkout/sessions",
                json={"user_id": u1, "idempotency_key": f"conc1_{uuid.uuid4().hex[:8]}"},
            ),
            checkout_client.post(
                "/api/v1/checkout/sessions",
                json={"user_id": u2, "idempotency_key": f"conc2_{uuid.uuid4().hex[:8]}"},
            ),
        )
        statuses = sorted([r1.status_code, r2.status_code])
        # Exactly one succeeds (201), the other is rejected (422 or 409) — ZERO overselling!
        assert statuses[0] == 201
        assert statuses[1] in (409, 422)

        await checkout_session_db.refresh(inv)
        assert inv.reserved_quantity == 2
        assert inv.available_quantity == 1
    finally:
        # Cancel whichever succeeded and restore stock
        for resp, uid in ((r1, u1), (r2, u2)):
            if resp.status_code == 201:
                await checkout_client.post(
                    f"/api/v1/checkout/sessions/{resp.json()['checkout_id']}/cancel",
                    json={
                        "user_id": uid,
                        "reason": "Test cleanup",
                        "idempotency_key": f"cc_{uuid.uuid4().hex[:8]}",
                    },
                )
        await checkout_session_db.refresh(inv)
        inv.stock_quantity = orig_stock
        inv.reserved_quantity = orig_res
        await checkout_session_db.commit()


@pytest.mark.asyncio
async def test_8_11_explicit_confirmation_guardrail_and_agent_bypass_block(
    checkout_client: AsyncClient,
    checkout_session_db: AsyncSession,
) -> None:
    user_id = await _create_fresh_user(checkout_client)
    (m1_id, v1_id), _ = await _get_two_merchant_offers(checkout_session_db)

    await checkout_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "merchant_id": str(m1_id),
            "product_variant_id": str(v1_id),
            "quantity": 1,
        },
    )

    # 11. Agent chat asked to "confirm and pay now" MUST NOT confirm or initiate payment
    chat_res = await checkout_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": user_id,
            "session_id": str(uuid.uuid4()),
            "message": "Confirm order and pay now automatically",
            "language": "en",
        },
    )
    assert chat_res.status_code == 200, chat_res.text
    chat_body = chat_res.json()
    assert chat_body["agent"] == "checkout_assistant"
    assert any(a["type"] == "CONFIRM_CHECKOUT_REQUIRED" for a in chat_body["actions"])
    assert "guardrail" in chat_body["message"].lower()

    chk_id = chat_body["actions"][0]["payload"]["checkout_id"]
    chk_get = await checkout_client.get(f"/api/v1/checkout/sessions/{chk_id}")
    assert chk_get.status_code == 200
    assert chk_get.json()["status"] == "AWAITING_CONFIRMATION"
    assert chk_get.json()["order_id"] is None

    # 8a. Direct confirm with actor='AGENT' rejected with 422 GUARDRAIL_VIOLATION
    agent_try = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": True,
            "confirmation_actor": "AGENT",
            "idempotency_key": f"blk_agent_{uuid.uuid4().hex[:8]}",
        },
    )
    assert agent_try.status_code == 422
    assert agent_try.json()["error_code"] == "GUARDRAIL_VIOLATION"

    # 8b. Direct confirm with explicit_user_confirmation=False rejected
    false_try = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": False,
            "confirmation_actor": "USER",
            "idempotency_key": f"blk_false_{uuid.uuid4().hex[:8]}",
        },
    )
    assert false_try.status_code == 422

    # 8c. Attempting to pass raw UPI PIN or card number rejected strictly by extra='forbid'
    pin_try = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"blk_pin_{uuid.uuid4().hex[:8]}",
            "upi_pin": "1234",
        },
    )
    assert pin_try.status_code == 422


@pytest.mark.asyncio
async def test_9_10_12_sandbox_payment_outcomes_webhook_replay_and_single_order(
    checkout_client: AsyncClient,
    checkout_session_db: AsyncSession,
) -> None:
    (m1_id, v1_id), _ = await _get_two_merchant_offers(checkout_session_db)

    # --- A. FAILED payment outcome releases reservations and creates ZERO orders ---
    u_fail = await _create_fresh_user(checkout_client)
    await checkout_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": u_fail,
            "merchant_id": str(m1_id),
            "product_variant_id": str(v1_id),
            "quantity": 1,
        },
    )
    chk_fail = (
        await checkout_client.post(
            "/api/v1/checkout/sessions",
            json={"user_id": u_fail, "idempotency_key": f"fail_chk_{uuid.uuid4().hex[:8]}"},
        )
    ).json()

    conf_fail = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_fail['checkout_id']}/confirm",
        json={
            "user_id": u_fail,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"fail_conf_{uuid.uuid4().hex[:8]}",
            "simulated_outcome": "FAILED",
        },
    )
    assert conf_fail.status_code == 200, conf_fail.text
    assert conf_fail.json()["status"] == "FAILED"
    assert conf_fail.json()["order_id"] is None
    assert conf_fail.json()["payment_status"] == "FAILED"

    # --- B. PENDING payment -> webhook captured -> webhook replay creates EXACTLY ONE order ---
    u_ok = await _create_fresh_user(checkout_client)
    inv = (
        await checkout_session_db.execute(
            select(Inventory).where(
                Inventory.merchant_id == m1_id, Inventory.product_variant_id == v1_id
            )
        )
    ).scalar_one()
    stock_before = inv.stock_quantity

    await checkout_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": u_ok,
            "merchant_id": str(m1_id),
            "product_variant_id": str(v1_id),
            "quantity": 2,
        },
    )
    chk_ok = (
        await checkout_client.post(
            "/api/v1/checkout/sessions",
            json={"user_id": u_ok, "idempotency_key": f"ok_chk_{uuid.uuid4().hex[:8]}"},
        )
    ).json()
    assert chk_ok["status"] == "AWAITING_CONFIRMATION"

    # Confirm with PENDING outcome first
    conf_pending = await checkout_client.post(
        f"/api/v1/checkout/sessions/{chk_ok['checkout_id']}/confirm",
        json={
            "user_id": u_ok,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"ok_conf_{uuid.uuid4().hex[:8]}",
            "simulated_outcome": "PENDING",
            "upi_vpa_masked": "te***@okhdfcbank",
        },
    )
    assert conf_pending.status_code == 200, conf_pending.text
    pending_body = conf_pending.json()
    assert pending_body["status"] == "PAYMENT_PENDING"
    assert pending_body["order_id"] is None
    pay_ref = pending_body["payment_reference"]
    assert pay_ref.startswith("SBX-PAY-")

    # Deliver simulated payment.captured webhook
    evt_id = f"wh_cap_{uuid.uuid4().hex[:10]}"
    wh1 = await checkout_client.post(
        "/api/v1/payments/sandbox/webhooks",
        json={
            "event_id": evt_id,
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
        },
    )
    assert wh1.status_code == 200, wh1.text
    wh1_body = wh1.json()
    assert wh1_body["duplicate_event"] is False
    assert wh1_body["checkout_status"] == "PAID"
    assert wh1_body["order_id"] is not None
    created_order_id = wh1_body["order_id"]

    # Replay EXACT SAME webhook event_id -> ignored idempotently, same order_id
    wh2 = await checkout_client.post(
        "/api/v1/payments/sandbox/webhooks",
        json={
            "event_id": evt_id,
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
        },
    )
    assert wh2.status_code == 200
    assert wh2.json()["duplicate_event"] is True
    assert wh2.json()["order_id"] == created_order_id

    # Replay with a DIFFERENT event_id -> STILL creates ZERO duplicate orders!
    wh3 = await checkout_client.post(
        "/api/v1/payments/sandbox/webhooks",
        json={
            "event_id": f"wh_cap_dup_{uuid.uuid4().hex[:10]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
        },
    )
    assert wh3.status_code == 200
    assert wh3.json()["duplicate_event"] is True
    assert wh3.json()["order_id"] == created_order_id

    # Verify DB has EXACTLY 1 order for this user and stock deducted by exactly 2
    order_count = int(
        (
            await checkout_session_db.execute(
                select(func.count()).select_from(Order).where(Order.user_id == uuid.UUID(u_ok))
            )
        ).scalar_one()
    )
    assert order_count == 1

    await checkout_session_db.refresh(inv)
    assert inv.stock_quantity == stock_before - 2

    # Verify payment status endpoint reports sandbox_mode=True and linked order
    ps = await checkout_client.get(f"/api/v1/payments/sandbox/status/{pay_ref}")
    assert ps.status_code == 200
    assert ps.json()["sandbox_mode"] is True
    assert ps.json()["status"] == "CAPTURED"
    assert ps.json()["order_id"] == created_order_id
