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
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.base import utc_now
from app.db.seed import seed_database
from app.domains.catalog.models import Inventory, Product, ProductVariant
from app.domains.operations.models import Notification
from app.domains.orders.models import Order
from app.domains.users.models import UserConsent
from app.main import create_app
from app.modules.multi_agent_orchestrator.tools import invoke_mcp_tool
from app.modules.post_purchase.adapters import LocalSandboxRefundAdapter
from app.modules.post_purchase.notifications import NotificationDispatcher

BACKEND_DIR = Path(__file__).resolve().parents[1]
PP_TEST_DB = "agentic_commerce_post_purchase_test"
INTERNAL_KEY = "demo-internal-tracking-key"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def pp_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, PP_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{PP_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{PP_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {PP_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {PP_TEST_DB}"))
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
                f"WHERE datname = '{PP_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {PP_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def pp_client(pp_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=pp_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        internal_tracking_api_key=INTERNAL_KEY,
        sandbox_payment_webhook_secret="demo-sandbox-webhook-secret",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def pp_db(pp_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(pp_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _create_user(
    client: AsyncClient, db: AsyncSession, *, with_wa_consent: bool = True
) -> str:
    sfx = uuid.uuid4().hex[:8]
    digits = str(uuid.uuid4().int)[:8]
    res = await client.post(
        "/api/v1/users",
        json={
            "full_name": f"PP Shopper {sfx}",
            "email": f"pp.{sfx}@example.in",
            "phone": f"+9195{digits}",
            "addresses": [
                {
                    "label": "Home",
                    "recipient_name": f"PP Shopper {sfx}",
                    "recipient_phone": f"+9195{digits}",
                    "address_line_1": "42 Residency Road",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "pincode": "560025",
                    "is_default": True,
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    uid = res.json()["id"]
    if with_wa_consent:
        db.add(
            UserConsent(
                user_id=uuid.UUID(uid),
                consent_type="ORDER_NOTIFICATIONS",
                consent_version="v1.0",
                granted=True,
                granted_at=utc_now(),
            )
        )
        await db.commit()
    return uid


async def _pick_catalog_offers(
    client: AsyncClient,
    *,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    distinct_merchants: int = 1,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"limit": 50, "in_stock": "true"}
    if min_price is not None:
        params["min_price"] = str(min_price)
    if max_price is not None:
        params["max_price"] = str(max_price)
    res = await client.get("/api/v1/catalog/search", params=params)
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    chosen: list[dict[str, Any]] = []
    seen_merchants: set[str] = set()
    for item in items:
        if distinct_merchants > 1:
            if item["merchant_id"] in seen_merchants:
                continue
            seen_merchants.add(item["merchant_id"])
            chosen.append(item)
            if len(chosen) == distinct_merchants:
                break
        else:
            chosen.append(item)
            break
    assert len(chosen) >= distinct_merchants, "Not enough matching catalog offers"
    return chosen


async def _checkout_and_pay(
    client: AsyncClient,
    user_id: str,
    offers: list[tuple[dict[str, Any], int]],
) -> dict[str, Any]:
    for offer, qty in offers:
        add_res = await client.post(
            "/api/v1/cart/items",
            json={
                "user_id": user_id,
                "merchant_id": offer["merchant_id"],
                "product_variant_id": offer["variant_id"],
                "quantity": qty,
            },
        )
        assert add_res.status_code == 201, add_res.text

    chk_res = await client.post(
        "/api/v1/checkout/sessions",
        json={"user_id": user_id, "idempotency_key": f"pp-chk-{uuid.uuid4().hex[:10]}"},
    )
    assert chk_res.status_code == 201, chk_res.text
    chk_id = chk_res.json()["checkout_id"]

    conf_res = await client.post(
        f"/api/v1/checkout/sessions/{chk_id}/confirm",
        json={
            "user_id": user_id,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"pp-conf-{uuid.uuid4().hex[:10]}",
            "payment_method": "UPI",
            "simulated_outcome": "SUCCESS",
        },
    )
    assert conf_res.status_code == 200, conf_res.text
    data = conf_res.json()
    assert data["status"] == "PAID"
    assert data["order_id"] is not None
    return data


async def _advance_single_shipment_to_delivered(
    client: AsyncClient, order_id: str, shipment_id: str
) -> None:
    headers = {"X-Internal-API-Key": INTERNAL_KEY}
    for ev in ("PROCESSING", "PACKED", "DISPATCHED", "OUT_FOR_DELIVERY", "DELIVERED"):
        r = await client.post(
            f"/api/v1/orders/{order_id}/tracking/events",
            headers=headers,
            json={"event_type": ev, "shipment_id": shipment_id},
        )
        assert r.status_code == 201, f"Event {ev} failed: {r.text}"


@pytest.mark.asyncio
async def test_1_2_3_ownership_tracking_transitions_and_multi_merchant_shipments(
    pp_client: AsyncClient,
    pp_db: AsyncSession,
) -> None:
    owner_id = await _create_user(pp_client, pp_db)
    other_id = await _create_user(pp_client, pp_db)
    offers = await _pick_catalog_offers(pp_client, max_price=Decimal("3000"), distinct_merchants=2)
    paid = await _checkout_and_pay(pp_client, owner_id, [(offers[0], 1), (offers[1], 1)])
    order_id = paid["order_id"]

    # 1. Order listing & ownership enforcement
    list_res = await pp_client.get("/api/v1/orders", params={"user_id": owner_id})
    assert list_res.status_code == 200
    assert any(o["id"] == order_id for o in list_res.json()["orders"])

    denied_detail = await pp_client.get(f"/api/v1/orders/{order_id}", params={"user_id": other_id})
    assert denied_detail.status_code == 403
    denied_trk = await pp_client.get(
        f"/api/v1/orders/{order_id}/tracking", params={"user_id": other_id}
    )
    assert denied_trk.status_code == 403

    # Multi-merchant checkout auto-created 2 shipments + ORDER_CONFIRMED event
    trk_res = await pp_client.get(
        f"/api/v1/orders/{order_id}/tracking", params={"user_id": owner_id}
    )
    assert trk_res.status_code == 200
    trk = trk_res.json()
    assert trk["simulated"] is True
    assert len(trk["shipments"]) == 2
    assert trk["timeline"][0]["event_type"] == "ORDER_CONFIRMED"
    s1, s2 = trk["shipments"][0]["id"], trk["shipments"][1]["id"]

    # 2. Protected internal tracking endpoint requires X-Internal-API-Key
    unauth = await pp_client.post(
        f"/api/v1/orders/{order_id}/tracking/events",
        json={"event_type": "PROCESSING", "shipment_id": s1},
    )
    assert unauth.status_code == 401

    # Invalid transition rejected (cannot jump ORDER_CONFIRMED -> DELIVERED)
    invalid = await pp_client.post(
        f"/api/v1/orders/{order_id}/tracking/events",
        headers={"X-Internal-API-Key": INTERNAL_KEY},
        json={"event_type": "DELIVERED", "shipment_id": s1},
    )
    assert invalid.status_code == 409
    assert invalid.json()["error_code"] == "INVALID_STATE_TRANSITION"

    # 3. Deliver shipment 1 only -> order should stay SHIPPED (not yet DELIVERED)
    await _advance_single_shipment_to_delivered(pp_client, order_id, s1)
    mid_trk = (
        await pp_client.get(f"/api/v1/orders/{order_id}/tracking", params={"user_id": owner_id})
    ).json()
    assert mid_trk["order_status"] == "SHIPPED"

    # Deliver shipment 2 -> order becomes DELIVERED
    await _advance_single_shipment_to_delivered(pp_client, order_id, s2)
    final_trk = (
        await pp_client.get(f"/api/v1/orders/{order_id}/tracking", params={"user_id": owner_id})
    ).json()
    assert final_trk["order_status"] == "DELIVERED"
    assert final_trk["delivered_at"] is not None


@pytest.mark.asyncio
async def test_4_5_partial_and_full_cancellation_stock_release_and_concurrency(
    pp_client: AsyncClient,
    pp_db: AsyncSession,
) -> None:
    user_id = await _create_user(pp_client, pp_db)
    offers = await _pick_catalog_offers(pp_client, max_price=Decimal("3000"), distinct_merchants=2)
    paid = await _checkout_and_pay(pp_client, user_id, [(offers[0], 1), (offers[1], 1)])
    order_id = paid["order_id"]

    ord_detail = (await pp_client.get(f"/api/v1/orders/{order_id}")).json()
    item_1 = ord_detail["items"][0]
    item_2 = ord_detail["items"][1]

    inv1_before = (
        await pp_db.execute(
            select(Inventory.stock_quantity).where(
                Inventory.product_variant_id == uuid.UUID(item_1["product_variant_id"]),
                Inventory.merchant_id == uuid.UUID(item_1["merchant_id"]),
            )
        )
    ).scalar_one()

    # Partial item-level cancellation
    partial = await pp_client.post(
        f"/api/v1/orders/{order_id}/cancel",
        json={
            "user_id": user_id,
            "reason": "Cancel only first item",
            "order_item_ids": [item_1["id"]],
        },
    )
    assert partial.status_code == 200, partial.text
    p_data = partial.json()
    assert p_data["cancellation_scope"] == "PARTIAL"
    assert p_data["payment_refunded"] is False
    assert p_data["inventory_released_units"] == item_1["quantity"]

    pp_db.expire_all()
    inv1_after = (
        await pp_db.execute(
            select(Inventory.stock_quantity).where(
                Inventory.product_variant_id == uuid.UUID(item_1["product_variant_id"]),
                Inventory.merchant_id == uuid.UUID(item_1["merchant_id"]),
            )
        )
    ).scalar_one()
    assert inv1_after == inv1_before + item_1["quantity"]

    # Concurrent cancellation on remaining item -> only one succeeds, second gets 409
    r1, r2 = await asyncio.gather(
        pp_client.post(
            f"/api/v1/orders/{order_id}/cancel",
            json={"user_id": user_id, "reason": "Concurrent cancel 1"},
        ),
        pp_client.post(
            f"/api/v1/orders/{order_id}/cancel",
            json={"user_id": user_id, "reason": "Concurrent cancel 2"},
        ),
    )
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409], f"Expected [200, 409], got {statuses}"
    assert item_2["id"] in (r1.json() if r1.status_code == 200 else r2.json())["cancelled_item_ids"]

    # Order cannot be cancelled after delivery
    offers_deliv = await _pick_catalog_offers(pp_client, max_price=Decimal("2500"))
    paid2 = await _checkout_and_pay(pp_client, user_id, [(offers_deliv[0], 1)])
    ord2 = paid2["order_id"]
    trk2 = (await pp_client.get(f"/api/v1/orders/{ord2}/tracking")).json()
    await _advance_single_shipment_to_delivered(pp_client, ord2, trk2["shipments"][0]["id"])
    cancel_after_deliv = await pp_client.post(
        f"/api/v1/orders/{ord2}/cancel",
        json={"user_id": user_id, "reason": "Too late"},
    )
    assert cancel_after_deliv.status_code == 409


@pytest.mark.asyncio
async def test_6_7_returns_windows_policies_partial_pickup_and_exchange_stock(
    pp_client: AsyncClient,
    pp_db: AsyncSession,
) -> None:
    user_id = await _create_user(pp_client, pp_db)
    offers = await _pick_catalog_offers(pp_client, max_price=Decimal("2500"))
    paid = await _checkout_and_pay(pp_client, user_id, [(offers[0], 2)])
    order_id = paid["order_id"]
    trk = (await pp_client.get(f"/api/v1/orders/{order_id}/tracking")).json()
    await _advance_single_shipment_to_delivered(pp_client, order_id, trk["shipments"][0]["id"])
    ord_detail = (await pp_client.get(f"/api/v1/orders/{order_id}")).json()
    item = ord_detail["items"][0]

    # Eligible partial return (1 of 2 units)
    elig = (
        await pp_client.get(
            f"/api/v1/orders/{order_id}/return-eligibility", params={"user_id": user_id}
        )
    ).json()
    assert elig["eligible"] is True

    ret_res = await pp_client.post(
        f"/api/v1/orders/{order_id}/returns",
        json={
            "user_id": user_id,
            "order_item_id": item["id"],
            "quantity": 1,
            "return_type": "RETURN",
            "reason_code": "DAMAGED",
            "reason_details": "Outer box crushed",
            "evidence_urls": ["https://example.local/evidence-1.jpg"],
            "idempotency_key": f"ret-idem-{uuid.uuid4().hex[:8]}",
        },
    )
    assert ret_res.status_code == 201, ret_res.text
    ret_data = ret_res.json()
    ret_id = ret_data["id"]
    assert ret_data["quantity"] == 1
    assert Decimal(ret_data["refund_amount"]) > Decimal("0")

    # Approve -> reverse pickup scheduled -> in transit -> received
    app_res = await pp_client.post(
        f"/api/v1/returns/{ret_id}/approve",
        json={"reviewer_id": "ops-lead", "notes": "Verified photo evidence"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "PICKUP_SCHEDULED"
    assert app_res.json()["pickup_tracking_number"].startswith("SIMREV-")

    in_tr = await pp_client.post(
        f"/api/v1/returns/{ret_id}/pickup/events",
        headers={"X-Internal-API-Key": INTERNAL_KEY},
        json={"event_type": "RETURN_IN_TRANSIT"},
    )
    assert in_tr.status_code == 200
    assert in_tr.json()["status"] == "PICKED_UP"

    rec = await pp_client.post(
        f"/api/v1/returns/{ret_id}/pickup/events",
        headers={"X-Internal-API-Key": INTERNAL_KEY},
        json={"event_type": "RETURN_RECEIVED"},
    )
    assert rec.status_code == 200
    assert rec.json()["status"] == "RECEIVED"

    # Exchange on the 2nd remaining unit: check stock validation & replacement_order_id is None
    # First create a second order to test exchange stock failure vs success cleanly
    paid_ex = await _checkout_and_pay(pp_client, user_id, [(offers[0], 1)])
    ord_ex = paid_ex["order_id"]
    trk_ex = (await pp_client.get(f"/api/v1/orders/{ord_ex}/tracking")).json()
    await _advance_single_shipment_to_delivered(pp_client, ord_ex, trk_ex["shipments"][0]["id"])

    # Pick an in-stock variant for exchange
    in_stock_variant_id = offers[0]["variant_id"]
    ex_res = await pp_client.post(
        f"/api/v1/orders/{ord_ex}/returns",
        json={
            "user_id": user_id,
            "return_type": "EXCHANGE",
            "reason_code": "SIZE_ISSUE",
            "replacement_variant_id": in_stock_variant_id,
        },
    )
    assert ex_res.status_code == 201, ex_res.text
    ex_data = ex_res.json()
    assert ex_data["return_type"] == "EXCHANGE"
    assert ex_data["replacement_order_id"] is None
    assert "NOT been created yet" in ex_data["replacement_note"]

    # Out-of-stock replacement variant -> 409
    paid_oos = await _checkout_and_pay(pp_client, user_id, [(offers[0], 1)])
    ord_oos = paid_oos["order_id"]
    trk_oos = (await pp_client.get(f"/api/v1/orders/{ord_oos}/tracking")).json()
    await _advance_single_shipment_to_delivered(pp_client, ord_oos, trk_oos["shipments"][0]["id"])
    oos_variant = ProductVariant(
        product_id=uuid.UUID(offers[0]["product_id"]),
        sku=f"OOS-SKU-{uuid.uuid4().hex[:6]}",
        variant_name="Out Of Stock Size",
        is_active=True,
    )
    pp_db.add(oos_variant)
    await pp_db.commit()
    ex_oos = await pp_client.post(
        f"/api/v1/orders/{ord_oos}/returns",
        json={
            "user_id": user_id,
            "return_type": "EXCHANGE",
            "reason_code": "SIZE_ISSUE",
            "replacement_variant_id": str(oos_variant.id),
        },
    )
    assert ex_oos.status_code == 409
    assert ex_oos.json()["error_code"] == "REPLACEMENT_OUT_OF_STOCK"

    # Expired window & non-returnable product policy
    ord_obj = (
        await pp_db.execute(select(Order).where(Order.id == uuid.UUID(ord_oos)))
    ).scalar_one()
    ord_obj.delivered_at = utc_now() - timedelta(days=30)
    await pp_db.commit()
    exp_elig = (
        await pp_client.get(
            f"/api/v1/orders/{ord_oos}/return-eligibility", params={"user_id": user_id}
        )
    ).json()
    assert exp_elig["eligible"] is False
    assert "expired" in exp_elig["reason"].lower()

    # Non-returnable product flag
    prod = (
        await pp_db.execute(select(Product).where(Product.id == uuid.UUID(offers[0]["product_id"])))
    ).scalar_one()
    orig_meta = dict(prod.metadata_json or {})
    prod.metadata_json = {**orig_meta, "returnable": False}
    ord_obj.delivered_at = utc_now()
    await pp_db.commit()
    nr_elig = (
        await pp_client.get(
            f"/api/v1/orders/{ord_oos}/return-eligibility", params={"user_id": user_id}
        )
    ).json()
    assert nr_elig["eligible"] is False
    assert "non-returnable" in nr_elig["reason"].lower()
    # Restore product metadata
    prod.metadata_json = orig_meta
    await pp_db.commit()


@pytest.mark.asyncio
async def test_8_9_10_refund_math_cap_idempotency_webhooks_human_approval_and_abuse(
    pp_client: AsyncClient,
    pp_db: AsyncSession,
) -> None:
    user_id = await _create_user(pp_client, pp_db)
    low_offers = await _pick_catalog_offers(pp_client, max_price=Decimal("2500"))
    paid_low = await _checkout_and_pay(pp_client, user_id, [(low_offers[0], 1)])
    ord_low = paid_low["order_id"]
    total_low = Decimal(paid_low["total_amount"])

    # 8. Partial refund <= ₹5,000 auto-approved; over-refund rejected (422)
    half_amt = (total_low / Decimal("2")).quantize(Decimal("0.01"))
    idem = f"rf-idem-{uuid.uuid4().hex[:8]}"
    rf1 = await pp_client.post(
        f"/api/v1/orders/{ord_low}/refunds",
        json={
            "user_id": user_id,
            "amount": str(half_amt),
            "reason": "Partial adjustment",
            "idempotency_key": idem,
        },
    )
    assert rf1.status_code == 201, rf1.text
    rf1_data = rf1.json()
    assert rf1_data["requires_human_approval"] is False
    assert rf1_data["approval_status"] == "AUTO_APPROVED"
    assert rf1_data["status"] == "PROCESSING"

    # 9a. Idempotent retry returns exact same refund ID
    rf1_dup = await pp_client.post(
        f"/api/v1/orders/{ord_low}/refunds",
        json={
            "user_id": user_id,
            "amount": str(half_amt),
            "reason": "Partial adjustment",
            "idempotency_key": idem,
        },
    )
    assert rf1_dup.status_code == 201
    assert rf1_dup.json()["id"] == rf1_data["id"]

    # Exceeding captured amount -> 422
    rf_over = await pp_client.post(
        f"/api/v1/orders/{ord_low}/refunds",
        json={
            "user_id": user_id,
            "amount": str(total_low),
            "reason": "Over-refund attempt",
        },
    )
    assert rf_over.status_code == 422
    assert rf_over.json()["error_code"] == "REFUND_EXCEEDS_CAPTURED_AMOUNT"

    # 9b. Signed webhook + invalid signature rejection + replay protection
    adapter = LocalSandboxRefundAdapter("demo-sandbox-webhook-secret")
    wh_body = {
        "event_id": f"evt_rf_ok_{uuid.uuid4().hex[:8]}",
        "event_type": "refund.succeeded",
        "provider_refund_id": rf1_data["provider_refund_id"],
    }
    bad_wh = await pp_client.post(
        f"/api/v1/refunds/{rf1_data['id']}/webhooks",
        headers={"X-Refund-Webhook-Signature": "bad-sig"},
        json=wh_body,
    )
    assert bad_wh.status_code == 401

    good_sig = adapter.sign_webhook_payload(wh_body)
    ok_wh = await pp_client.post(
        f"/api/v1/refunds/{rf1_data['id']}/webhooks",
        headers={"X-Refund-Webhook-Signature": good_sig},
        json=wh_body,
    )
    assert ok_wh.status_code == 200, ok_wh.text
    assert ok_wh.json()["refund"]["status"] == "SUCCEEDED"
    assert ok_wh.json()["replayed"] is False

    replay_wh = await pp_client.post(
        f"/api/v1/refunds/{rf1_data['id']}/webhooks",
        headers={"X-Refund-Webhook-Signature": good_sig},
        json=wh_body,
    )
    assert replay_wh.status_code == 200
    assert replay_wh.json()["replayed"] is True

    # 10a. High-value refund (> ₹5,000) requires human approval
    high_offers = await _pick_catalog_offers(pp_client, min_price=Decimal("6000"))
    paid_high = await _checkout_and_pay(pp_client, user_id, [(high_offers[0], 1)])
    ord_high = paid_high["order_id"]

    rf_high = await pp_client.post(
        f"/api/v1/orders/{ord_high}/refunds",
        json={
            "user_id": user_id,
            "reason": "High value item returned",
            "auto_dispatch_sandbox": True,
        },
    )
    assert rf_high.status_code == 201, rf_high.text
    rf_high_data = rf_high.json()
    assert rf_high_data["requires_human_approval"] is True
    assert rf_high_data["approval_status"] == "PENDING_HUMAN_APPROVAL"
    assert rf_high_data["status"] == "REQUESTED"

    # Approve high-value refund via human approval endpoint
    rf_approved = await pp_client.post(
        f"/api/v1/refunds/{rf_high_data['id']}/approve",
        json={
            "approver_id": "finance-ops-manager",
            "approved": True,
            "notes": "Verified warehouse receipt",
            "auto_dispatch_sandbox": True,
            "simulate_outcome": "SUCCEEDED",
        },
    )
    assert rf_approved.status_code == 200, rf_approved.text
    assert rf_approved.json()["status"] == "SUCCEEDED"
    assert rf_approved.json()["approval_status"] == "APPROVED"

    # 10b. Repeat-abuse escalation (>= 3 refunds in 30d -> PENDING_HUMAN_APPROVAL)
    paid_3 = await _checkout_and_pay(pp_client, user_id, [(low_offers[0], 1)])
    rf3 = await pp_client.post(
        f"/api/v1/orders/{paid_3['order_id']}/refunds",
        json={"user_id": user_id, "reason": "Third refund"},
    )
    assert rf3.status_code == 201
    paid_4 = await _checkout_and_pay(pp_client, user_id, [(low_offers[0], 1)])
    rf4 = await pp_client.post(
        f"/api/v1/orders/{paid_4['order_id']}/refunds",
        json={"user_id": user_id, "reason": "Fourth refund (abuse check)"},
    )
    assert rf4.status_code == 201
    assert rf4.json()["requires_human_approval"] is True
    assert "Repeat-refund" in (rf4.json()["escalation_reason"] or "")


@pytest.mark.asyncio
async def test_11_12_13_igm_grievance_agent_guardrails_and_notification_dedup(
    pp_client: AsyncClient,
    pp_db: AsyncSession,
) -> None:
    user_id = await _create_user(pp_client, pp_db, with_wa_consent=True)
    other_id = await _create_user(pp_client, pp_db, with_wa_consent=False)
    offers = await _pick_catalog_offers(pp_client, max_price=Decimal("2500"))
    paid = await _checkout_and_pay(pp_client, user_id, [(offers[0], 1)])
    order_id = paid["order_id"]

    # 11. ONDC IGM Grievance workflow: create -> inbound seller event -> escalate -> resolve
    g_res = await pp_client.post(
        "/api/v1/igm/issues",
        json={
            "user_id": user_id,
            "order_id": order_id,
            "category": "DAMAGED_PRODUCT",
            "description": "Seal was broken on delivery",
        },
    )
    assert g_res.status_code == 201, g_res.text
    g_data = g_res.json()
    issue_id = g_data["id"]
    assert g_data["simulated"] is True
    assert g_data["status"] == "OPEN"
    assert g_data["external_igm_id"].startswith("SIM-IGM-")
    assert g_data["support_ticket_id"] is not None

    ev_res = await pp_client.post(
        f"/api/v1/igm/issues/{issue_id}/events",
        json={
            "direction": "INBOUND",
            "event_type": "SELLER_ACKNOWLEDGED",
            "to_status": "ACKNOWLEDGED",
            "actor_type": "MERCHANT",
            "summary": "Seller acknowledged grievance for review",
        },
    )
    assert ev_res.status_code == 200
    assert ev_res.json()["status"] == "ACKNOWLEDGED"

    esc_res = await pp_client.post(
        f"/api/v1/igm/issues/{issue_id}/escalate",
        json={"user_id": user_id, "reason": "No resolution offered within SLA"},
    )
    assert esc_res.status_code == 200
    assert esc_res.json()["status"] == "ESCALATED"

    res_res = await pp_client.post(
        f"/api/v1/igm/issues/{issue_id}/resolve",
        json={"resolution_summary": "Replacement and courtesy credit issued"},
    )
    assert res_res.status_code == 200
    assert res_res.json()["status"] == "RESOLVED"
    assert len(res_res.json()["events"]) == 4

    # 12. Customer Resolution Agent guardrails: cannot cancel without explicit confirmation
    chat_cancel = await pp_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": user_id,
            "session_id": str(uuid.uuid4()),
            "message": f"Cancel my order {paid['order_number']} right now",
            "language": "en",
        },
    )
    assert chat_cancel.status_code == 200, chat_cancel.text
    c_body = chat_cancel.json()
    assert c_body["agent"] == "customer_support"
    assert "confirmation" in c_body["message"].lower()
    # Verify order is STILL CONFIRMED (not mutated by agent!)
    ord_check = (await pp_client.get(f"/api/v1/orders/{order_id}")).json()
    assert ord_check["status"] == "CONFIRMED"

    # Direct MCP tool bypass check: ownership violation raises 403
    with pytest.raises(Exception) as exc_info:
        await invoke_mcp_tool(
            pp_db,
            "track_order",
            {"user_id": other_id, "order_id": order_id},
        )
    assert "not authorized" in str(exc_info.value).lower()

    # 13. Notification deduplication + consent enforcement
    dispatcher = NotificationDispatcher()
    dedup_key = f"TEST_DEDUP:{order_id}"
    first_batch = await dispatcher.dispatch_event(
        pp_db,
        user_id=uuid.UUID(user_id),
        notification_type="ORDER_DISPATCHED",
        title="Order Dispatched",
        body="Simulated dispatch alert",
        dedup_base_key=dedup_key,
    )
    second_batch = await dispatcher.dispatch_event(
        pp_db,
        user_id=uuid.UUID(user_id),
        notification_type="ORDER_DISPATCHED",
        title="Order Dispatched",
        body="Simulated dispatch alert",
        dedup_base_key=dedup_key,
    )
    await pp_db.commit()
    assert len(first_batch) == 2  # IN_APP + simulated WHATSAPP (consent granted)
    assert len(second_batch) == 0  # Deduplicated cleanly!

    count_stmt = select(func.count(Notification.id)).where(
        Notification.user_id == uuid.UUID(user_id),
        Notification.dedup_key.like(f"%:{dedup_key}"),
    )
    assert (await pp_db.execute(count_stmt)).scalar_one() == 2

    # User without consent gets IN_APP only (no WHATSAPP)
    no_consent_batch = await dispatcher.dispatch_event(
        pp_db,
        user_id=uuid.UUID(other_id),
        notification_type="ORDER_DISPATCHED",
        title="Order Dispatched",
        body="In-app only",
        dedup_base_key=f"NO_CONSENT:{order_id}",
    )
    await pp_db.commit()
    assert len(no_consent_batch) == 1
    assert no_consent_batch[0].channel == "IN_APP"
