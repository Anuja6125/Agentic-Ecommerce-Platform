from __future__ import annotations

import asyncio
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
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.cart.models import Coupon, CouponRedemption
from app.domains.catalog.models import Inventory, ProductPrice
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.orders.models import MerchantFulfillmentGroup, Order, OrderItem, Shipment
from app.main import create_app
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    allocate_amount_proportionally,
    calculate_item_gst,
    calculate_merchant_shipping,
)
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY, invoke_mcp_tool

BACKEND_DIR = Path(__file__).resolve().parents[1]
UCART_TEST_DB = "agentic_commerce_ucart_test"
INTERNAL_KEY = "demo-internal-tracking-key"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def ucart_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, UCART_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{UCART_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{UCART_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {UCART_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {UCART_TEST_DB}"))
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
                f"WHERE datname = '{UCART_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {UCART_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def ucart_client(ucart_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=ucart_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        internal_tracking_api_key=INTERNAL_KEY,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def ucart_db(ucart_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(ucart_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _new_user(client: AsyncClient) -> str:
    sfx = uuid.uuid4().hex[:8]
    digits = str(uuid.uuid4().int)[:8]
    res = await client.post(
        "/api/v1/users",
        json={
            "full_name": f"Universal Shopper {sfx}",
            "email": f"ucart.{sfx}@example.in",
            "phone": f"+9195{digits}",
            "addresses": [
                {
                    "label": "Home",
                    "recipient_name": f"Universal Shopper {sfx}",
                    "recipient_phone": f"+9195{digits}",
                    "address_line_1": "22 Indiranagar 100ft Rd",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "pincode": "560038",
                    "is_default": True,
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _get_three_merchant_offers(
    db: AsyncSession,
) -> list[tuple[Merchant, ProductPrice]]:
    merchants = list((await db.execute(select(Merchant).order_by(Merchant.code))).scalars().all())
    assert len(merchants) >= 3
    offers: list[tuple[Merchant, ProductPrice]] = []
    used_variants: set[uuid.UUID] = set()
    for m in merchants[:3]:
        rows = list(
            (
                await db.execute(
                    select(ProductPrice)
                    .where(
                        ProductPrice.merchant_id == m.id,
                        ProductPrice.is_active.is_(True),
                        ProductPrice.selling_price >= Decimal("1000.00"),
                    )
                    .order_by(ProductPrice.selling_price.asc())
                )
            )
            .scalars()
            .all()
        )
        chosen = next((r for r in rows if r.product_variant_id not in used_variants), rows[0])
        used_variants.add(chosen.product_variant_id)
        offers.append((m, chosen))
    return offers


def test_3_4_5_decimal_gst_shipping_and_missing_config_validation() -> None:
    # 3 & 5. Inclusive and exclusive GST calculation + exact CGST/SGST penny reconciliation
    incl = calculate_item_gst(
        unit_price_inr=Decimal("1180.00"),
        quantity=1,
        gst_rate_pct=Decimal("18.00"),
        gst_inclusive=True,
    )
    assert incl.error_code is None
    assert incl.taxable_amount_inr == Decimal("1000.00")
    assert incl.gst_amount_inr == Decimal("180.00")
    assert incl.cgst_amount_inr == Decimal("90.00")
    assert incl.sgst_amount_inr == Decimal("90.00")
    assert incl.line_total_inr == Decimal("1180.00")

    excl = calculate_item_gst(
        unit_price_inr=Decimal("999.00"),
        quantity=1,
        gst_rate_pct=Decimal("5.00"),
        gst_inclusive=False,
    )
    assert excl.taxable_amount_inr == Decimal("999.00")
    assert excl.gst_amount_inr == Decimal("49.95")
    assert excl.cgst_amount_inr + excl.sgst_amount_inr == excl.gst_amount_inr
    assert excl.line_total_inr == Decimal("1048.95")

    # Missing/invalid GST configuration produces explicit error (never fabricates)
    bad_tax = calculate_item_gst(
        unit_price_inr=Decimal("500.00"),
        quantity=1,
        gst_rate_pct=None,
        gst_inclusive=True,
    )
    assert bad_tax.error_code == "MISSING_TAX_CONFIGURATION"

    # Proportional penny-reconciled allocation sums exactly to target
    shares = allocate_amount_proportionally(
        Decimal("100.00"), [Decimal("333.33"), Decimal("333.33"), Decimal("333.34")]
    )
    assert sum(shares, Decimal("0.00")) == Decimal("100.00")

    # 4. Missing merchant shipping settings produces explicit validation error (never fabricates)
    dummy_m = Merchant(
        code="unconfigured-seller",
        name="Unconfigured Seller",
        legal_name="Unconfigured Seller LLP",
        integration_type="DIRECT_D2C",
        support_email="x@example.in",
    )
    missing_ship = calculate_merchant_shipping(
        merchant=dummy_m, merchant_setting=None, merchant_subtotal_inr=Decimal("500.00")
    )
    assert missing_ship.error_code == "MISSING_SHIPPING_CONFIGURATION"

    cfg = MerchantSetting(
        merchant_id=uuid.uuid4(),
        free_delivery_threshold_inr=Decimal("799.00"),
        standard_delivery_charge_inr=Decimal("49.00"),
        return_window_days=10,
    )
    below = calculate_merchant_shipping(
        merchant=dummy_m, merchant_setting=cfg, merchant_subtotal_inr=Decimal("500.00")
    )
    assert below.shipping_charge_inr == Decimal("49.00")
    assert below.amount_to_free_delivery_inr == Decimal("299.00")
    assert below.is_estimate_only is True
    assert below.return_window_days == 10

    above = calculate_merchant_shipping(
        merchant=dummy_m, merchant_setting=cfg, merchant_subtotal_inr=Decimal("800.00")
    )
    assert above.shipping_charge_inr == Decimal("0.00")
    assert above.amount_to_free_delivery_inr == Decimal("0.00")


@pytest.mark.asyncio
async def test_1_2_6_7_8_12_17_18_universal_cart_coupons_concurrency_ownership_and_mcp(
    ucart_client: AsyncClient,
    ucart_db: AsyncSession,
) -> None:
    user_a = await _new_user(ucart_client)
    user_b = await _new_user(ucart_client)
    offers = await _get_three_merchant_offers(ucart_db)

    # 1. Add items from all 3 distinct merchants into ONE universal cart (with idempotency key)
    idem_add = f"idem_add_{uuid.uuid4().hex[:8]}"
    first_m, first_p = offers[0]
    r1 = await ucart_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_a,
            "merchant_id": str(first_m.id),
            "product_variant_id": str(first_p.product_variant_id),
            "quantity": 1,
            "idempotency_key": idem_add,
        },
    )
    assert r1.status_code == 201, r1.text
    # Replay same idempotency_key must NOT double quantity!
    r1_dup = await ucart_client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_a,
            "merchant_id": str(first_m.id),
            "product_variant_id": str(first_p.product_variant_id),
            "quantity": 1,
            "idempotency_key": idem_add,
        },
    )
    assert r1_dup.status_code == 201
    assert r1_dup.json()["items"][0]["quantity"] == 1

    for m, p in offers[1:]:
        add_r = await ucart_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": user_a,
                "merchant_id": str(m.id),
                "product_variant_id": str(p.product_variant_id),
                "quantity": 2,
            },
        )
        assert add_r.status_code == 201, add_r.text

    # 2. Merchant-grouped universal summary shows all 3 merchants
    summary_res = await ucart_client.get(f"/api/v1/cart/{user_a}/summary")
    assert summary_res.status_code == 200, summary_res.text
    summary = summary_res.json()
    assert len(summary["merchant_groups"]) == 3
    assert summary["totals"]["merchant_count"] == 3
    cart_version = summary["cart_version"]
    first_item_id = summary["merchant_groups"][0]["items"][0]["cart_item_id"]

    # 17. Ownership enforcement: user_b cannot modify user_a's cart item
    hijack = await ucart_client.patch(
        f"/api/v1/cart/items/{first_item_id}",
        json={"user_id": user_b, "quantity": 3},
    )
    assert hijack.status_code == 403
    assert hijack.json()["error_code"] == "CART_OWNERSHIP_DENIED"

    # 12. Optimistic version conflict on stale cart version
    stale_upd = await ucart_client.patch(
        f"/api/v1/cart/items/{first_item_id}",
        json={"user_id": user_a, "quantity": 2, "expected_cart_version": cart_version + 99},
    )
    assert stale_upd.status_code == 409

    # Valid quantity update with current cart version & idempotency
    ok_upd = await ucart_client.patch(
        f"/api/v1/cart/items/{first_item_id}",
        json={
            "user_id": user_a,
            "quantity": 2,
            "expected_cart_version": cart_version,
            "idempotency_key": f"idem_upd_{uuid.uuid4().hex[:8]}",
        },
    )
    assert ok_upd.status_code == 200
    assert ok_upd.json()["version"] == cart_version + 1

    # 6, 7, 8. Coupon optimization across cart + merchant + delivery + expired coupons
    opt_res = await ucart_client.post(
        f"/api/v1/cart/{user_a}/coupons/optimize",
        json={
            "coupon_codes": ["WELCOME10", "FESTIVE250", "EXPIRED99", "BOGUS404"],
            "auto_optimize": True,
        },
    )
    assert opt_res.status_code == 200, opt_res.text
    opt = opt_res.json()
    assert Decimal(opt["total_discount_inr"]) > Decimal("0.00")
    assert Decimal(opt["optimized_payable_inr"]) < Decimal(opt["original_payable_inr"])
    # Selected stack must NOT include both mutually exclusive CART_PROMO coupons
    sel_codes = {c["code"] for c in opt["selected_coupons"]}
    assert not ({"WELCOME10", "FESTIVE250"}.issubset(sel_codes))
    # Rejected list explains expired and non-existent codes clearly
    rej_map = {r["code"]: r["reason_code"] for r in opt["rejected_coupons"]}
    assert rej_map.get("EXPIRED99") == "COUPON_EXPIRED"
    assert rej_map.get("BOGUS404") == "INVALID_COUPON"
    # Funding attribution reconciles exactly
    assert Decimal(opt["total_platform_funded_inr"]) + Decimal(
        opt["total_merchant_funded_inr"]
    ) == Decimal(opt["total_discount_inr"])

    # Incompatible manual stack rejected cleanly
    bad_stack = await ucart_client.post(
        f"/api/v1/cart/{user_a}/coupons/apply",
        json={"coupon_codes": ["WELCOME10", "FESTIVE250"], "auto_optimize": False},
    )
    assert bad_stack.status_code == 422

    # 18. Read-only MCP tools registered & executable without mutating cart
    assert MCP_TOOL_REGISTRY["preview_universal_cart"].mutating is False
    assert MCP_TOOL_REGISTRY["optimize_cart_coupons"].mutating is False
    mcp_prev, _ = await invoke_mcp_tool(
        ucart_db, "preview_universal_cart", {"user_id": user_a, "auto_optimize_coupons": True}
    )
    assert mcp_prev["totals"]["merchant_count"] == 3
    mcp_opt, _ = await invoke_mcp_tool(
        ucart_db, "optimize_cart_coupons", {"user_id": user_a, "auto_optimize": True}
    )
    assert Decimal(mcp_opt["total_savings_inr"]) > Decimal("0.00")


@pytest.mark.asyncio
async def test_10_11_13_14_16_18_19_price_stock_blocking_splitting_aggregation_and_refunds(
    ucart_client: AsyncClient,
    ucart_db: AsyncSession,
) -> None:
    user_a = await _new_user(ucart_client)
    user_b = await _new_user(ucart_client)
    offers = await _get_three_merchant_offers(ucart_db)

    for m, p in offers:
        res = await ucart_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": user_a,
                "merchant_id": str(m.id),
                "product_variant_id": str(p.product_variant_id),
                "quantity": 1,
            },
        )
        assert res.status_code == 201

    # 10. Live price change blocks strict_price_lock checkout until explicit user refresh
    m0, p0 = offers[0]
    price_row = await ucart_db.get(ProductPrice, p0.id)
    assert price_row is not None
    orig_price = price_row.selling_price
    price_row.selling_price = orig_price + Decimal("120.00")
    await ucart_db.commit()

    try:
        strict_val = await ucart_client.post(
            "/api/v1/checkout/validate",
            json={"user_id": user_a, "strict_price_lock": True, "auto_optimize_coupons": True},
        )
        assert strict_val.status_code == 200
        assert strict_val.json()["valid"] is False
        assert any(e["code"] == "STALE_PRICE_DETECTED" for e in strict_val.json()["errors"])

        # Explicit user refresh syncs snapshot without silent mutation
        ref = await ucart_client.post(f"/api/v1/cart/{user_a}/refresh-prices", json={})
        assert ref.status_code == 200
        strict_after = await ucart_client.post(
            "/api/v1/checkout/validate",
            json={"user_id": user_a, "strict_price_lock": True, "auto_optimize_coupons": True},
        )
        assert strict_after.json()["valid"] is True
        assert strict_after.json()["price_changes_detected"] is False
    finally:
        price_row.selling_price = orig_price
        await ucart_db.commit()
        await ucart_client.post(f"/api/v1/cart/{user_a}/refresh-prices", json={})

    # 11. Insufficient stock blocks checkout creation
    inv_row = (
        await ucart_db.execute(
            select(Inventory).where(
                Inventory.product_variant_id == p0.product_variant_id,
                Inventory.merchant_id == m0.id,
            )
        )
    ).scalar_one()
    orig_stock = inv_row.stock_quantity
    inv_row.stock_quantity = 0
    await ucart_db.commit()
    try:
        oos_chk = await ucart_client.post(
            "/api/v1/checkout/sessions",
            json={
                "user_id": user_a,
                "auto_optimize_coupons": True,
                "idempotency_key": f"idem_oos_{uuid.uuid4().hex[:8]}",
            },
        )
        assert oos_chk.status_code == 422
    finally:
        inv_row.stock_quantity = orig_stock
        await ucart_db.commit()

    # 13. Create immutable checkout session with optimized coupons & confirm once
    chk_res = await ucart_client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": user_a,
            "auto_optimize_coupons": True,
            "idempotency_key": f"idem_3m_{uuid.uuid4().hex[:8]}",
        },
    )
    assert chk_res.status_code == 201, chk_res.text
    chk_id = chk_res.json()["checkout_id"]

    # 18. LLM bypass rejected by checkout guardrail
    llm_try = await ucart_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_a,
            "explicit_user_confirmation": True,
            "confirmation_actor": "LLM",
            "idempotency_key": f"idem_llm_{uuid.uuid4().hex[:8]}",
        },
    )
    assert llm_try.status_code == 422
    assert llm_try.json()["error_code"] == "GUARDRAIL_VIOLATION"

    # Confirm once with explicit USER confirmation (idempotency replay tested!)
    conf_idem = f"idem_conf_{uuid.uuid4().hex[:8]}"
    conf_1 = await ucart_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_a,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": conf_idem,
            "simulated_outcome": "SUCCESS",
        },
    )
    assert conf_1.status_code == 200, conf_1.text
    conf_body = conf_1.json()
    assert conf_body["status"] == "PAID"
    order_id = conf_body["order_id"]
    assert order_id is not None
    assert len(conf_body["fulfillment_groups"]) == 3

    # Replay confirmation -> identical order, zero duplicates
    conf_2 = await ucart_client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_a,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": conf_idem,
            "simulated_outcome": "SUCCESS",
        },
    )
    assert conf_2.status_code == 200
    assert conf_2.json()["order_id"] == order_id

    # 19. Duplicate payment webhook replay -> ignored idempotently, zero duplicate orders
    wh_replay = await ucart_client.post(
        "/api/v1/payments/sandbox/webhooks",
        json={
            "event_id": f"sbx_evt_{conf_idem}",
            "event_type": "payment.captured",
            "payment_reference": conf_body["payment_reference"],
        },
    )
    assert wh_replay.status_code == 200
    assert wh_replay.json()["duplicate_event"] is True

    # 17. Fulfillment-groups ownership check
    fg_denied = await ucart_client.get(
        f"/api/v1/orders/{order_id}/fulfillment-groups", params={"user_id": user_b}
    )
    assert fg_denied.status_code == 403

    fg_ok = await ucart_client.get(
        f"/api/v1/orders/{order_id}/fulfillment-groups", params={"user_id": user_a}
    )
    assert fg_ok.status_code == 200
    fgs = fg_ok.json()
    assert len(fgs) == 3
    # Sum of split merchant payables equals parent order total down to ₹0.01
    split_sum = sum((Decimal(g["payable_amount"]) for g in fgs), Decimal("0.00"))
    assert split_sum == Decimal(conf_body["total_amount"])

    # 14. Parent/child order status aggregation: delivering 1 of 3 merchants MUST NOT mark DELIVERED
    shipments = list(
        (await ucart_db.execute(select(Shipment).where(Shipment.order_id == uuid.UUID(order_id))))
        .scalars()
        .all()
    )
    assert len(shipments) == 3

    for ev in ("DISPATCHED", "OUT_FOR_DELIVERY", "DELIVERED"):
        tr = await ucart_client.post(
            f"/api/v1/orders/{order_id}/tracking/events",
            headers={"X-Internal-API-Key": INTERNAL_KEY},
            json={"event_type": ev, "shipment_id": str(shipments[0].id)},
        )
        assert tr.status_code == 201, tr.text
    assert tr.json()["order_status"] != "DELIVERED"

    # 16. Step 6 partial cancellation & refund compatibility on an unshipped merchant item
    items_rows = list(
        (await ucart_db.execute(select(OrderItem).where(OrderItem.order_id == uuid.UUID(order_id))))
        .scalars()
        .all()
    )
    item_m2 = next(i for i in items_rows if i.merchant_id == shipments[1].merchant_id)
    canc = await ucart_client.post(
        f"/api/v1/orders/{order_id}/cancel",
        json={
            "user_id": user_a,
            "order_item_ids": [str(item_m2.id)],
            "reason": "Changed mind on merchant 2 item",
            "idempotency_key": f"idem_pcan_{uuid.uuid4().hex[:8]}",
        },
    )
    assert canc.status_code == 200, canc.text
    assert canc.json()["cancellation_scope"] == "PARTIAL"
    assert canc.json()["payment_refunded"] is False

    # Deliver the remaining active merchant shipment (shipments[2]) -> parent order now DELIVERED!
    for ev in ("DISPATCHED", "OUT_FOR_DELIVERY", "DELIVERED"):
        tr2 = await ucart_client.post(
            f"/api/v1/orders/{order_id}/tracking/events",
            headers={"X-Internal-API-Key": INTERNAL_KEY},
            json={"event_type": ev, "shipment_id": str(shipments[2].id)},
        )
        assert tr2.status_code == 201, tr2.text
    assert tr2.json()["order_status"] == "DELIVERED"

    # Step 6 partial refund works cleanly for cancelled merchant item
    rf = await ucart_client.post(
        f"/api/v1/orders/{order_id}/refunds",
        json={
            "user_id": user_a,
            "amount": canc.json()["refundable_amount"],
            "reason": "Partial merchant item cancellation refund",
            "idempotency_key": f"idem_prf_{uuid.uuid4().hex[:8]}",
        },
    )
    assert rf.status_code == 201, rf.text


@pytest.mark.asyncio
async def test_9_15_concurrent_coupon_redemption_and_partial_merchant_failure(
    ucart_client: AsyncClient,
    ucart_db: AsyncSession,
) -> None:
    offers = await _get_three_merchant_offers(ucart_db)

    # 9. Concurrent coupon redemption race on a usage_limit=1 coupon
    scarce_code = f"ONCE{uuid.uuid4().hex[:6].upper()}"
    scarce_coupon = Coupon(
        code=scarce_code,
        description="Single-use flash coupon for concurrency test",
        scope="CART",
        discount_type="FLAT",
        discount_value=Decimal("100.00"),
        max_discount_amount=Decimal("100.00"),
        min_order_amount=Decimal("500.00"),
        usage_limit=1,
        per_user_limit=1,
        funding_source="PLATFORM",
        merchant_funding_pct=Decimal("0.00"),
        is_stackable=False,
        is_active=True,
    )
    ucart_db.add(scarce_coupon)
    await ucart_db.commit()

    u1 = await _new_user(ucart_client)
    u2 = await _new_user(ucart_client)
    m0, p0 = offers[0]
    m1, p1 = offers[1]

    for uid in (u1, u2):
        await ucart_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": uid,
                "merchant_id": str(m0.id),
                "product_variant_id": str(p0.product_variant_id),
                "quantity": 1,
            },
        )
        await ucart_client.post(
            "/api/v1/cart/items",
            json={
                "user_id": uid,
                "merchant_id": str(m1.id),
                "product_variant_id": str(p1.product_variant_id),
                "quantity": 1,
            },
        )

    c1 = await ucart_client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": u1,
            "coupon_code": scarce_code,
            "idempotency_key": f"race1_{uuid.uuid4().hex[:8]}",
        },
    )
    c2 = await ucart_client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": u2,
            "coupon_code": scarce_code,
            "idempotency_key": f"race2_{uuid.uuid4().hex[:8]}",
        },
    )
    assert c1.status_code == 201 and c2.status_code == 201

    # Confirm both concurrently; row lock guarantees AT MOST 1 succeeds!
    res1, res2 = await asyncio.gather(
        ucart_client.post(
            f"/api/v1/checkout/sessions/{c1.json()['checkout_id']}/confirm",
            json={
                "user_id": u1,
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
                "idempotency_key": f"rconf1_{uuid.uuid4().hex[:8]}",
                "simulated_outcome": "SUCCESS",
                # 15. Also verify partial merchant failure on winning order!
                "simulate_failed_merchant_id": str(m1.id),
            },
        ),
        ucart_client.post(
            f"/api/v1/checkout/sessions/{c2.json()['checkout_id']}/confirm",
            json={
                "user_id": u2,
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
                "idempotency_key": f"rconf2_{uuid.uuid4().hex[:8]}",
                "simulated_outcome": "SUCCESS",
            },
        ),
    )
    statuses = sorted([res1.status_code, res2.status_code])
    assert statuses == [200, 409], f"Expected [200, 409], got {statuses}: {res1.text} | {res2.text}"

    # Verify exactly 1 redemption recorded in DB
    red_count = (
        await ucart_db.execute(
            select(func.count(CouponRedemption.id)).where(
                CouponRedemption.coupon_code == scarce_code
            )
        )
    ).scalar_one()
    assert red_count == 1

    # 15. Verify partial merchant failure produced 1 FAILED + 1 CONFIRMED fulfillment group
    winner = res1 if res1.status_code == 200 else res2
    if winner is res1:
        fgs = winner.json()["fulfillment_groups"]
        assert len(fgs) == 2
        fg_statuses = {fg["status"] for fg in fgs}
        assert fg_statuses == {"CONFIRMED", "FAILED"}
        parent = await ucart_db.get(Order, uuid.UUID(winner.json()["order_id"]))
        assert parent is not None
        assert parent.status == "PROCESSING"
        fg_rows = list(
            (
                await ucart_db.execute(
                    select(MerchantFulfillmentGroup).where(
                        MerchantFulfillmentGroup.order_id == parent.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any(fg.failure_reason is not None for fg in fg_rows)
