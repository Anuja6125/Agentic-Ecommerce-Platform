from __future__ import annotations

import hashlib
import hmac
import json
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
from app.domains.catalog.models import ProductPrice, ProductVariant
from app.domains.orders.models import Order
from app.domains.payments.models import Payment, PaymentLedgerEvent
from app.main import create_app
from app.modules.payment_settlement.providers import (
    PaymentProviderUnavailableError,
    RazorpayTestPaymentProvider,
)
from app.modules.payment_settlement.sandbox_adapter import SANDBOX_WEBHOOK_SECRET

BACKEND_DIR = Path(__file__).resolve().parents[1]
UPI_TEST_DB = "agentic_commerce_upi_step12_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


def _sign_sandbox_body(payload: dict) -> tuple[bytes, str]:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(SANDBOX_WEBHOOK_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return raw, sig


@pytest_asyncio.fixture(scope="module")
async def upi_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, UPI_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{UPI_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{UPI_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {UPI_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {UPI_TEST_DB}"))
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
                f"WHERE datname = '{UPI_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {UPI_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def upi_client(upi_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=upi_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        payment_default_provider="local_sandbox",
        upi_autopay_enabled=False,
        auto_order_payment_auth_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def upi_db(upi_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(upi_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _create_ready_checkout(client: AsyncClient, db: AsyncSession, user_id: str) -> dict:
    """Add an active seeded product to cart and create an AWAITING_CONFIRMATION checkout."""
    row = (
        await db.execute(
            select(ProductVariant, ProductPrice)
            .join(ProductPrice, ProductPrice.product_variant_id == ProductVariant.id)
            .where(ProductPrice.is_active.is_(True), ProductPrice.selling_price <= Decimal("3000"))
            .order_by(ProductPrice.selling_price.asc())
            .limit(1)
        )
    ).first()
    assert row is not None
    var, price = row

    cart_resp = await client.post("/api/v1/cart", json={"user_id": user_id})
    assert cart_resp.status_code in (200, 201)

    add_resp = await client.post(
        "/api/v1/cart/items",
        json={
            "user_id": user_id,
            "product_variant_id": str(var.id),
            "merchant_id": str(price.merchant_id),
            "quantity": 1,
        },
    )
    assert add_resp.status_code in (200, 201), add_resp.text

    chk_resp = await client.post(
        "/api/v1/checkout/sessions",
        json={
            "user_id": user_id,
            "idempotency_key": f"chk-{uuid.uuid4().hex[:10]}",
            "auto_optimize_coupons": False,
        },
    )
    assert chk_resp.status_code == 201, chk_resp.text
    return chk_resp.json()


async def _get_two_users(client: AsyncClient) -> tuple[str, str]:
    users = (await client.get("/api/v1/users?limit=5")).json()
    assert len(users) >= 2
    return str(users[0]["id"]), str(users[1]["id"])


@pytest.mark.asyncio
async def test_1_provider_discovery_capabilities_and_live_key_refusal(
    upi_client: AsyncClient,
    upi_db: AsyncSession,
) -> None:
    """Verify honest provider capabilities, live key refusal, and PCI/PIN field prohibition."""
    resp = await upi_client.get("/api/v1/payments/providers")
    assert resp.status_code == 200
    data = resp.json()
    assert data["default_provider"] == "local_sandbox"
    assert data["upi_autopay_enabled"] is False
    assert data["auto_order_payment_auth_enabled"] is False
    assert data["sandbox_only_enforced"] is True

    by_id = {p["provider_id"]: p for p in data["providers"]}
    assert by_id["local_sandbox"]["health_status"] == "HEALTHY"
    assert by_id["local_sandbox"]["upi_intent"] is True
    assert by_id["local_sandbox"]["upi_collect"] is True
    assert by_id["local_sandbox"]["rupay_credit_card_on_upi"] is False
    assert by_id["local_sandbox"]["upi_autopay"] is False
    assert by_id["razorpay_test"]["health_status"] == "UNCONFIGURED"
    assert by_id["cashfree_sandbox"]["health_status"] == "UNCONFIGURED"

    # Production Razorpay key must be strictly refused
    live_provider = RazorpayTestPaymentProvider(
        Settings(razorpay_test_key_id="rzp_live_forbidden", razorpay_test_key_secret="sec")
    )
    with pytest.raises(PaymentProviderUnavailableError, match="prohibited"):
        await live_provider.health_check()

    # PCI / UPI PIN fields strictly rejected
    user_id, _ = await _get_two_users(upi_client)
    chk = await _create_ready_checkout(upi_client, upi_db, user_id)
    pci_resp = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user_id,
            "checkout_id": chk["checkout_id"],
            "idempotency_key": f"pci-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "upi_pin": "123456",
        },
    )
    assert pci_resp.status_code == 422
    assert pci_resp.json()["error_code"] == "PCI_SENSITIVE_DATA_PROHIBITED"


@pytest.mark.asyncio
async def test_2_upi_intent_return_webhook_capture_replay_and_contradictory_callbacks(
    upi_client: AsyncClient,
    upi_db: AsyncSession,
) -> None:
    """Test UPI Intent, return check, bad sig, amount/currency mismatch, capture & replay."""
    user_id, _ = await _get_two_users(upi_client)
    chk = await _create_ready_checkout(upi_client, upi_db, user_id)
    checkout_id = chk["checkout_id"]
    total_inr = chk["total_amount"]

    # Guardrail: AGENT cannot initiate UPI payment
    agent_blocked = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "idempotency_key": f"ag-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "AGENT",
        },
    )
    assert agent_blocked.status_code == 422
    assert agent_blocked.json()["error_code"] == "GUARDRAIL_VIOLATION"

    # Initiate UPI Intent with explicit USER confirmation
    idem = f"upi-int-{uuid.uuid4().hex[:10]}"
    init_resp = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "idempotency_key": idem,
            "provider": "local_sandbox",
            "upi_app": "GPAY",
            "expected_amount_inr": total_inr,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert init_resp.status_code == 201, init_resp.text
    pay = init_resp.json()
    pay_ref = pay["payment_reference"]
    assert pay["status"] == "PENDING"
    assert pay["intent_uri"].startswith("tez://upi/pay?")
    assert pay["idempotent_replay"] is False

    # Duplicate initiation with same idempotency_key returns existing payment
    dup_resp = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "idempotency_key": idem,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert dup_resp.status_code == 201
    assert dup_resp.json()["idempotent_replay"] is True
    assert dup_resp.json()["payment_reference"] == pay_ref

    # Client return claiming SUCCESS must NOT mark payment captured
    ret_resp = await upi_client.post(
        f"/api/v1/payments/upi/{pay_ref}/return",
        json={"user_id": user_id, "client_reported_status": "SUCCESS"},
    )
    assert ret_resp.status_code == 200
    assert ret_resp.json()["client_redirect_trusted"] is False
    assert ret_resp.json()["internal_payment_status"] == "PENDING"

    # Invalid webhook HMAC signature -> 401
    bad_raw, _ = _sign_sandbox_body(
        {
            "event_id": f"evt-bad-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": total_inr,
            "currency": "INR",
        }
    )
    bad_sig = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=bad_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": "deadbeef"},
    )
    assert bad_sig.status_code == 401
    assert bad_sig.json()["error_code"] == "INVALID_WEBHOOK_SIGNATURE"

    # Amount mismatch webhook -> FAILED (never captured)
    amt_raw, amt_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-amt-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": "1.00",
            "currency": "INR",
        }
    )
    amt_resp = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=amt_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": amt_sig},
    )
    assert amt_resp.status_code == 200
    assert amt_resp.json()["processing_status"] == "FAILED"
    assert amt_resp.json()["payment_status"] == "PENDING"

    # Currency mismatch webhook -> FAILED
    cur_raw, cur_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-cur-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": total_inr,
            "currency": "USD",
        }
    )
    cur_resp = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=cur_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": cur_sig},
    )
    assert cur_resp.status_code == 200
    assert cur_resp.json()["processing_status"] == "FAILED"

    # Verified payment.captured webhook -> creates EXACTLY 1 Order
    cap_event_id = f"evt-cap-{uuid.uuid4().hex[:8]}"
    cap_raw, cap_sig = _sign_sandbox_body(
        {
            "event_id": cap_event_id,
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": total_inr,
            "currency": "INR",
        }
    )
    cap_resp = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=cap_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": cap_sig},
    )
    assert cap_resp.status_code == 200, cap_resp.text
    cap = cap_resp.json()
    assert cap["processing_status"] == "PROCESSED"
    assert cap["signature_verified"] is True
    assert cap["payment_status"] == "CAPTURED"
    assert cap["order_id"] is not None

    # Replay same webhook -> duplicate_event=True, zero duplicate orders
    rep_resp = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=cap_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": cap_sig},
    )
    assert rep_resp.status_code == 200
    assert rep_resp.json()["duplicate_event"] is True
    assert rep_resp.json()["processing_status"] == "IGNORED"

    # Contradictory late payment.failed & out-of-order payment.pending ignored cleanly
    for ev_t in ("payment.failed", "payment.pending"):
        late_raw, late_sig = _sign_sandbox_body(
            {
                "event_id": f"evt-late-{uuid.uuid4().hex[:8]}",
                "event_type": ev_t,
                "payment_reference": pay_ref,
                "amount_inr": total_inr,
                "currency": "INR",
            }
        )
        late_r = await upi_client.post(
            "/api/v1/payments/webhooks/local_sandbox",
            content=late_raw,
            headers={"Content-Type": "application/json", "X-Webhook-Signature": late_sig},
        )
        assert late_r.status_code == 200
        assert late_r.json()["processing_status"] == "IGNORED"
        assert late_r.json()["out_of_order_or_contradictory"] is True

    order_count = (
        await upi_db.execute(
            select(func.count(Order.id)).where(Order.idempotency_key == f"chk_order_{checkout_id}")
        )
    ).scalar_one()
    assert order_count == 1


@pytest.mark.asyncio
async def test_3_upi_collect_vpa_validation_expiry_late_capture_and_provider_faults(
    upi_client: AsyncClient,
    upi_db: AsyncSession,
) -> None:
    """Test UPI Collect VPA syntax, expiry, late capture conflict, and provider timeout/503."""
    user_id, _ = await _get_two_users(upi_client)
    chk = await _create_ready_checkout(upi_client, upi_db, user_id)
    checkout_id = chk["checkout_id"]
    total_inr = chk["total_amount"]

    # Invalid VPA rejected
    bad_vpa = await upi_client.post(
        "/api/v1/payments/upi/collect",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "vpa": "not-a-valid-vpa",
            "idempotency_key": f"badvpa-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert bad_vpa.status_code == 422
    assert bad_vpa.json()["error_code"] == "INVALID_UPI_VPA"

    # Provider timeout -> 504; Provider unavailable -> 503
    to_resp = await upi_client.post(
        "/api/v1/payments/upi/collect",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "vpa": "aarav@okhdfcbank",
            "idempotency_key": f"to-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "simulation": {"provider_timeout": True},
        },
    )
    assert to_resp.status_code == 504
    assert to_resp.json()["error_code"] == "PAYMENT_PROVIDER_TIMEOUT"

    unavail_resp = await upi_client.post(
        "/api/v1/payments/upi/collect",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "vpa": "aarav@okhdfcbank",
            "idempotency_key": f"unav-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "simulation": {"provider_unavailable": True},
        },
    )
    assert unavail_resp.status_code == 503

    # Valid UPI Collect forced to expire immediately
    col_resp = await upi_client.post(
        "/api/v1/payments/upi/collect",
        json={
            "user_id": user_id,
            "checkout_id": checkout_id,
            "vpa": "aarav.sharma@okhdfcbank",
            "idempotency_key": f"col-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "simulation": {"force_expiry_immediately": True},
        },
    )
    assert col_resp.status_code == 201
    pay_ref = col_resp.json()["payment_reference"]
    assert "***" in col_resp.json()["upi_vpa_masked"]

    # Server-side status check marks expired payment EXPIRED
    rcpt = await upi_client.get(f"/api/v1/payments/upi/{pay_ref}?user_id={user_id}")
    assert rcpt.status_code == 200
    assert rcpt.json()["status"] == "EXPIRED"

    # Delayed capture webhook after EXPIRED -> flagged LATE_CAPTURE_CONFLICT, no order created
    late_cap_raw, late_cap_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-latecap-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": total_inr,
            "currency": "INR",
        }
    )
    lc_r = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=late_cap_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": late_cap_sig},
    )
    assert lc_r.status_code == 200
    assert lc_r.json()["processing_status"] == "IGNORED"
    assert lc_r.json()["out_of_order_or_contradictory"] is True

    # Verify ledger captured LATE_CAPTURE_CONFLICT
    pay_row = (
        await upi_db.execute(select(Payment).where(Payment.transaction_reference == pay_ref))
    ).scalar_one()
    events = (
        (
            await upi_db.execute(
                select(PaymentLedgerEvent.event_type).where(
                    PaymentLedgerEvent.payment_id == pay_row.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert "PAYMENT_EXPIRED" in events
    assert "LATE_CAPTURE_CONFLICT" in events


@pytest.mark.asyncio
async def test_4_full_partial_refunds_and_settlement_reconciliation_exceptions(
    upi_client: AsyncClient,
    upi_db: AsyncSession,
) -> None:
    """Test partial/full provider-backed refunds + settlement matched & all exception types."""
    user_id, _ = await _get_two_users(upi_client)
    chk = await _create_ready_checkout(upi_client, upi_db, user_id)
    total_dec = Decimal(chk["total_amount"])

    init_r = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user_id,
            "checkout_id": chk["checkout_id"],
            "idempotency_key": f"rfpay-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    pay = init_r.json()
    pay_ref = pay["payment_reference"]
    prov_pay_id = pay["provider_payment_id"]

    # Capture payment via authenticated webhook
    cap_raw, cap_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-rfcap-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay_ref,
            "amount_inr": str(total_dec),
            "currency": "INR",
        }
    )
    assert (
        await upi_client.post(
            "/api/v1/payments/webhooks/local_sandbox",
            content=cap_raw,
            headers={"Content-Type": "application/json", "X-Webhook-Signature": cap_sig},
        )
    ).json()["payment_status"] == "CAPTURED"

    # Partial refund (₹100.00) -> PROCESSING until verified webhook
    partial_amt = Decimal("100.00")
    rf1_r = await upi_client.post(
        f"/api/v1/payments/upi/{pay_ref}/refunds",
        json={
            "user_id": user_id,
            "amount_inr": str(partial_amt),
            "reason": "Partial adjustment",
            "idempotency_key": f"rf1-{uuid.uuid4().hex[:8]}",
        },
    )
    assert rf1_r.status_code == 201, rf1_r.text
    rf1 = rf1_r.json()
    assert rf1["status"] == "PROCESSING"

    # Excess refund blocked (> remaining captured)
    over_rf = await upi_client.post(
        f"/api/v1/payments/upi/{pay_ref}/refunds",
        json={
            "user_id": user_id,
            "amount_inr": str(total_dec),
            "reason": "Over-refund attempt",
            "idempotency_key": f"rfover-{uuid.uuid4().hex[:8]}",
        },
    )
    assert over_rf.status_code == 409
    assert over_rf.json()["error_code"] == "REFUND_EXCEEDS_CAPTURED_AMOUNT"

    # Reconcile partial refund via authenticated webhook -> PARTIALLY_REFUNDED
    rfwh_raw, rfwh_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-rf1-{uuid.uuid4().hex[:8]}",
            "event_type": "refund.succeeded",
            "payment_reference": pay_ref,
            "provider_refund_id": rf1["provider_refund_id"],
            "amount_inr": str(partial_amt),
            "currency": "INR",
        }
    )
    rfwh_r = await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=rfwh_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": rfwh_sig},
    )
    assert rfwh_r.status_code == 200
    assert rfwh_r.json()["refund_status"] == "SUCCEEDED"
    assert rfwh_r.json()["payment_status"] == "PARTIALLY_REFUNDED"

    # Create a second captured payment for clean settlement matching + short/over/dup tests
    chk2 = await _create_ready_checkout(upi_client, upi_db, user_id)
    pay2 = (
        await upi_client.post(
            "/api/v1/payments/upi/intent",
            json={
                "user_id": user_id,
                "checkout_id": chk2["checkout_id"],
                "idempotency_key": f"stlpay2-{uuid.uuid4().hex[:8]}",
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
            },
        )
    ).json()
    cap2_raw, cap2_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-stl2-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay2["payment_reference"],
            "amount_inr": chk2["total_amount"],
            "currency": "INR",
        }
    )
    await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=cap2_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": cap2_sig},
    )

    # Create a third captured payment for overpaid exception
    chk3 = await _create_ready_checkout(upi_client, upi_db, user_id)
    pay3 = (
        await upi_client.post(
            "/api/v1/payments/upi/intent",
            json={
                "user_id": user_id,
                "checkout_id": chk3["checkout_id"],
                "idempotency_key": f"stlpay3-{uuid.uuid4().hex[:8]}",
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
            },
        )
    ).json()
    cap3_raw, cap3_sig = _sign_sandbox_body(
        {
            "event_id": f"evt-stl3-{uuid.uuid4().hex[:8]}",
            "event_type": "payment.captured",
            "payment_reference": pay3["payment_reference"],
            "amount_inr": chk3["total_amount"],
            "currency": "INR",
        }
    )
    await upi_client.post(
        "/api/v1/payments/webhooks/local_sandbox",
        content=cap3_raw,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": cap3_sig},
    )

    # Import settlement batch exercising: MATCHED, DUPLICATE, SHORT_PAID, OVERPAID, UNMATCHED
    expected_after_refund = total_dec - partial_amt
    batch_resp = await upi_client.post(
        "/api/v1/payments/settlements/import",
        json={
            "provider": "local_sandbox",
            "report_reference": f"STL-BATCH-{uuid.uuid4().hex[:8]}",
            "report_date": "2026-12-09",
            "rows": [
                {
                    "settlement_reference": f"STL-OK-{uuid.uuid4().hex[:6]}",
                    "provider_payment_id": prov_pay_id,
                    "gross_amount_inr": str(expected_after_refund),
                    "net_amount_inr": str(expected_after_refund),
                    "utr_number": "UTR0001MATCH",
                },
                {
                    "settlement_reference": f"STL-DUP-{uuid.uuid4().hex[:6]}",
                    "provider_payment_id": prov_pay_id,
                    "gross_amount_inr": str(expected_after_refund),
                    "net_amount_inr": str(expected_after_refund),
                    "utr_number": "UTR0002DUP",
                },
                {
                    "settlement_reference": f"STL-SHORT-{uuid.uuid4().hex[:6]}",
                    "provider_payment_id": pay2["provider_payment_id"],
                    "gross_amount_inr": str(Decimal(chk2["total_amount"]) - Decimal("25.00")),
                    "net_amount_inr": str(Decimal(chk2["total_amount"]) - Decimal("25.00")),
                    "utr_number": "UTR0003SHORT",
                },
                {
                    "settlement_reference": f"STL-OVER-{uuid.uuid4().hex[:6]}",
                    "provider_payment_id": pay3["provider_payment_id"],
                    "gross_amount_inr": str(Decimal(chk3["total_amount"]) + Decimal("50.00")),
                    "net_amount_inr": str(Decimal(chk3["total_amount"]) + Decimal("50.00")),
                    "utr_number": "UTR0004OVER",
                },
                {
                    "settlement_reference": f"STL-UNM-{uuid.uuid4().hex[:6]}",
                    "provider_payment_id": "sbx_unknown_pay_999",
                    "gross_amount_inr": "500.00",
                    "net_amount_inr": "500.00",
                    "utr_number": "UTR0005UNM",
                },
            ],
        },
    )
    assert batch_resp.status_code == 201, batch_resp.text
    batch = batch_resp.json()
    assert batch["status"] == "COMPLETED_WITH_EXCEPTIONS"
    assert batch["matched_count"] == 1
    assert batch["duplicate_count"] == 1
    assert batch["short_paid_count"] == 1
    assert batch["overpaid_count"] == 1
    assert batch["unmatched_count"] == 1
    assert batch["exception_count"] == 4

    # Verify Finance visibility endpoints
    excs = (
        await upi_client.get(f"/api/v1/payments/settlements/exceptions?batch_id={batch['id']}")
    ).json()
    assert {e["exception_type"] for e in excs} == {
        "DUPLICATE",
        "SHORT_PAID",
        "OVERPAID",
        "UNMATCHED",
    }


@pytest.mark.asyncio
async def test_5_autopay_disabled_guardrail_and_user_ownership(
    upi_client: AsyncClient,
    upi_db: AsyncSession,
) -> None:
    """Verify UPI AutoPay disabled-state guardrail and strict cross-user ownership isolation."""
    user1, user2 = await _get_two_users(upi_client)

    # AutoPay capabilities disclose disabled state honestly
    ap = (await upi_client.get("/api/v1/payments/autopay/capabilities")).json()
    assert ap["upi_autopay_enabled"] is False
    assert ap["auto_order_payment_auth_enabled"] is False
    assert ap["provider_mandate_support_verified"] is False

    # AGENT attempting mandate creation -> 422 GUARDRAIL_VIOLATION
    ag_ap = await upi_client.post(
        "/api/v1/payments/autopay/mandates",
        json={
            "user_id": user1,
            "max_per_order_inr": "2000.00",
            "monthly_cap_inr": "10000.00",
            "explicit_user_confirmation": True,
            "confirmation_actor": "AGENT",
        },
    )
    assert ag_ap.status_code == 422
    assert ag_ap.json()["error_code"] == "GUARDRAIL_VIOLATION"

    # USER attempting mandate creation while disabled -> 403 AUTOPAY_DISABLED
    usr_ap = await upi_client.post(
        "/api/v1/payments/autopay/mandates",
        json={
            "user_id": user1,
            "max_per_order_inr": "2000.00",
            "monthly_cap_inr": "10000.00",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert usr_ap.status_code == 403
    assert usr_ap.json()["error_code"] == "AUTOPAY_DISABLED"

    # Cross-user payment ownership enforcement
    chk = await _create_ready_checkout(upi_client, upi_db, user1)
    forbidden_init = await upi_client.post(
        "/api/v1/payments/upi/intent",
        json={
            "user_id": user2,
            "checkout_id": chk["checkout_id"],
            "idempotency_key": f"own-{uuid.uuid4().hex[:8]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert forbidden_init.status_code == 403
    assert forbidden_init.json()["error_code"] == "PAYMENT_OWNERSHIP_DENIED"

    pay = (
        await upi_client.post(
            "/api/v1/payments/upi/intent",
            json={
                "user_id": user1,
                "checkout_id": chk["checkout_id"],
                "idempotency_key": f"own-ok-{uuid.uuid4().hex[:8]}",
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
            },
        )
    ).json()
    forbidden_get = await upi_client.get(
        f"/api/v1/payments/upi/{pay['payment_reference']}?user_id={user2}"
    )
    assert forbidden_get.status_code == 403
    assert forbidden_get.json()["error_code"] == "PAYMENT_OWNERSHIP_DENIED"
