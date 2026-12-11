from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.catalog.models import ProductPrice
from app.domains.ondc.models import OndcDeadLetter, OndcProtocolMessage, OndcTransaction
from app.domains.orders.models import MerchantFulfillmentGroup, Order
from app.main import create_app
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY
from app.modules.ondc_beckn.signing import (
    create_beckn_authorization_header,
    derive_deterministic_keypair,
    ed25519_public_key,
    ed25519_sign,
    ed25519_verify,
    redact_sensitive_payload,
    verify_beckn_authorization_header,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ONDC_TEST_DB = "agentic_commerce_ondc_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def ondc_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, ONDC_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{ONDC_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{ONDC_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {ONDC_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {ONDC_TEST_DB}"))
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
                f"WHERE datname = '{ONDC_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {ONDC_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def ondc_client(ondc_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=ondc_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        ondc_env="simulator",
        ondc_max_retries=2,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def ondc_db(ondc_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(ondc_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _get_two_users(client: AsyncClient) -> tuple[str, str]:
    resp = await client.get("/api/v1/users?limit=5")
    assert resp.status_code == 200
    users = resp.json()
    assert len(users) >= 2
    return str(users[0]["id"]), str(users[1]["id"])


def test_1_rfc8032_ed25519_and_beckn_signature_verification() -> None:
    """Verify official RFC 8032 Test Vector #1 + ONDC BLAKE-512 header verification + redaction."""
    # RFC 8032 Section 7.1 TEST 1 (empty message)
    sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    expected_pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    expected_sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    pk = ed25519_public_key(sk)
    assert pk == expected_pk
    sig = ed25519_sign(sk, b"")
    assert sig == expected_sig
    assert ed25519_verify(pk, b"", sig) is True
    assert ed25519_verify(pk, b"tampered", sig) is False

    # ONDC BLAKE-512 Authorization header round-trip
    priv_b64, pub_b64 = derive_deterministic_keypair("unit-test-sub")
    raw_body = b'{"context":{"action":"on_search"},"message":{}}'
    now_ts = int(time.time())
    header = create_beckn_authorization_header(
        raw_body=raw_body,
        subscriber_id="bpp.test.sim",
        unique_key_id="k1",
        private_key_b64=priv_b64,
        created=now_ts,
        ttl_seconds=300,
    )
    ok = verify_beckn_authorization_header(
        header_value=header,
        raw_body=raw_body,
        public_key_b64=pub_b64,
        now_ts=now_ts + 5,
    )
    assert ok.valid is True
    assert ok.subscriber_id == "bpp.test.sim"

    # Tampered body rejected
    bad_body = verify_beckn_authorization_header(
        header_value=header,
        raw_body=b'{"context":{"action":"on_search"},"message":{"tampered":true}}',
        public_key_b64=pub_b64,
        now_ts=now_ts + 5,
    )
    assert bad_body.valid is False
    assert bad_body.reason_code == "INVALID_SIGNATURE"

    # Expired header rejected
    expired = verify_beckn_authorization_header(
        header_value=header,
        raw_body=raw_body,
        public_key_b64=pub_b64,
        now_ts=now_ts + 900,
    )
    assert expired.valid is False
    assert expired.reason_code == "SIGNATURE_EXPIRED"

    # Redaction strips secrets and PII
    redacted = redact_sensitive_payload(
        {
            "authorization": "Signature ...",
            "nested": {"phone": "+919999999999", "email": "a@b.com", "sku": "SKU-1"},
        }
    )
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["nested"]["phone"] == "[REDACTED]"
    assert redacted["nested"]["email"] == "[REDACTED]"
    assert redacted["nested"]["sku"] == "SKU-1"


@pytest.mark.asyncio
async def test_2_full_7_lifecycle_ops_multi_seller_split_and_parent_aggregation(
    ondc_client: AsyncClient,
    ondc_db: AsyncSession,
) -> None:
    """Test all 7 Beckn ops + async callbacks, replay protection, guardrails, and aggregation."""
    user_id, _ = await _get_two_users(ondc_client)

    # Health check discloses SIMULATOR_ONLY honestly
    health_resp = await ondc_client.get("/api/v1/ondc/health")
    assert health_resp.status_code == 200
    health = health_resp.json()
    assert health["connectivity_status"] == "SIMULATOR_ONLY"
    assert health["live_network_connected"] is False
    assert len(health["simulated_sellers"]) == 3

    # 1. SEARCH across all 3 simulated sellers
    search_resp = await ondc_client.post(
        "/api/v1/ondc/search",
        json={"user_id": user_id, "query": "all", "city": "std:080"},
    )
    assert search_resp.status_code == 201
    search = search_resp.json()
    tx_id = search["transaction_id"]
    assert search["simulated"] is True
    assert search["sellers_queried"] == 3
    assert search["sellers_responded"] == 3
    assert len(search["offers"]) >= 3
    assert all(o["is_inventory_reserved"] is False for o in search["offers"])

    # Pick one offer from two distinct sellers for multi-seller order splitting
    by_bpp: dict[str, dict] = {}
    for off in search["offers"]:
        by_bpp.setdefault(off["bpp_id"], off)
    assert len(by_bpp) >= 2
    chosen = list(by_bpp.values())[:2]
    bpp1, bpp2 = chosen[0]["bpp_id"], chosen[1]["bpp_id"]

    # 2. SELECT across both sellers
    sel_resp = await ondc_client.post(
        "/api/v1/ondc/select",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "items": [
                {
                    "bpp_id": o["bpp_id"],
                    "provider_id": o["provider_id"],
                    "item_id": o["item_id"],
                    "fulfillment_id": o["fulfillment_id"],
                    "quantity": 1,
                }
                for o in chosen
            ],
        },
    )
    assert sel_resp.status_code == 200
    sel = sel_resp.json()
    assert sel["lifecycle_state"] == "SELECT_RECEIVED"
    assert len(sel["seller_quotes"]) == 2
    assert Decimal(sel["grand_total_inr"]) > Decimal("0.00")

    # 3. INIT
    init_resp = await ondc_client.post(
        "/api/v1/ondc/init",
        json={"user_id": user_id, "transaction_id": tx_id, "payment_method": "UPI"},
    )
    assert init_resp.status_code == 200
    init_data = init_resp.json()
    assert init_data["lifecycle_state"] == "INIT_RECEIVED"
    assert init_data["requires_explicit_user_confirmation"] is True

    # 4a. GUARDRAIL CHECK: Missing explicit confirmation -> 422
    blocked1 = await ondc_client.post(
        "/api/v1/ondc/confirm",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "idempotency_key": f"idem-blocked-1-{uuid.uuid4().hex[:6]}",
            "explicit_user_confirmation": False,
            "confirmation_actor": "USER",
        },
    )
    assert blocked1.status_code == 422

    # 4b. GUARDRAIL CHECK: AGENT attempting to confirm -> 422
    blocked2 = await ondc_client.post(
        "/api/v1/ondc/confirm",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "idempotency_key": f"idem-blocked-2-{uuid.uuid4().hex[:6]}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "AGENT",
        },
    )
    assert blocked2.status_code == 422

    # 4c. CONFIRM with explicit USER confirmation + defer_callback=True (async callback test)
    confirm_idem = f"idem-confirm-{uuid.uuid4().hex[:8]}"
    conf_resp = await ondc_client.post(
        "/api/v1/ondc/confirm",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "idempotency_key": confirm_idem,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "payment_method": "UPI",
            "simulation": {"defer_callback": True},
        },
    )
    assert conf_resp.status_code == 200
    conf_data = conf_resp.json()
    assert conf_data["lifecycle_state"] == "CONFIRM_SENT"
    assert len(conf_data["deferred_callbacks"]) == 2

    # Deliver async signed on_confirm callbacks via HTTP callback endpoint
    for cb in conf_data["deferred_callbacks"]:
        cb_resp = await ondc_client.post(
            "/api/v1/ondc/callbacks/on_confirm",
            content=cb["raw_body_text"].encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": cb["authorization"],
            },
        )
        assert cb_resp.status_code == 200
        assert cb_resp.json()["message"]["ack"]["status"] == "ACK"

    # Replay first on_confirm callback -> idempotent ACK, zero duplicate orders!
    replay_cb = conf_data["deferred_callbacks"][0]
    replay_resp = await ondc_client.post(
        "/api/v1/ondc/callbacks/on_confirm",
        content=replay_cb["raw_body_text"].encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": replay_cb["authorization"],
        },
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["message"]["ack"]["status"] == "ACK"

    # Replay confirm endpoint with same idempotency_key -> idempotent_replay=True
    conf_replay = await ondc_client.post(
        "/api/v1/ondc/confirm",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "idempotency_key": confirm_idem,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert conf_replay.status_code == 200
    assert conf_replay.json()["idempotent_replay"] is True
    order_id = conf_replay.json()["order_id"]
    assert order_id is not None

    # Verify DB has exactly 1 parent order and 2 MerchantFulfillmentGroups
    order_count = (
        await ondc_db.execute(
            select(func.count(Order.id)).where(Order.idempotency_key == f"ondc-order:{tx_id}")
        )
    ).scalar_one()
    assert order_count == 1
    fg_count = (
        await ondc_db.execute(
            select(func.count(MerchantFulfillmentGroup.id)).where(
                MerchantFulfillmentGroup.order_id == uuid.UUID(order_id)
            )
        )
    ).scalar_one()
    assert fg_count == 2

    # 5. STATUS: Deliver seller 1 only -> parent order stays SHIPPED (not DELIVERED yet)
    st_resp = await ondc_client.post(
        "/api/v1/ondc/status",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "bpp_id": bpp1,
            "simulate_next_state": "Order-delivered",
        },
    )
    assert st_resp.status_code == 200
    assert st_resp.json()["parent_order_status"] == "SHIPPED"

    # 6. UPDATE: Delivery instruction update to seller 2
    upd_resp = await ondc_client.post(
        "/api/v1/ondc/update",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "bpp_id": bpp2,
            "update_target": "fulfillment",
            "instructions": "Call buyer at gate before delivery",
            "idempotency_key": f"idem-upd-{uuid.uuid4().hex[:8]}",
        },
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["ack_status"] == "ACK"

    # 7. CANCEL seller 2 fulfillment group -> seller 2 CANCELLED, parent aggregates to DELIVERED!
    cancel_resp = await ondc_client.post(
        "/api/v1/ondc/cancel",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "bpp_id": bpp2,
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
            "idempotency_key": f"idem-canc-{uuid.uuid4().hex[:8]}",
        },
    )
    assert cancel_resp.status_code == 200
    canc_data = cancel_resp.json()
    assert bpp2 in canc_data["cancelled_bpp_ids"]
    assert canc_data["parent_order_status"] == "DELIVERED"

    # Inspect transaction audit log
    detail_resp = await ondc_client.get(f"/api/v1/ondc/transactions/{tx_id}?user_id={user_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    actions_logged = {m["action"] for m in detail["messages"]}
    assert {
        "search",
        "on_search",
        "select",
        "on_select",
        "init",
        "on_init",
        "confirm",
        "on_confirm",
        "status",
        "on_status",
        "update",
        "on_update",
        "cancel",
        "on_cancel",
    }.issubset(actions_logged)


@pytest.mark.asyncio
async def test_3_callback_security_invalid_sig_schema_skew_and_out_of_order(
    ondc_client: AsyncClient,
    ondc_db: AsyncSession,
) -> None:
    """Verify schema rejection, invalid sig rejection, timestamp skew, and out-of-order DLQ."""
    user_id, _ = await _get_two_users(ondc_client)

    # Start a transaction in SEARCH_RECEIVED state
    s_resp = await ondc_client.post(
        "/api/v1/ondc/search",
        json={"user_id": user_id, "query": "all"},
    )
    assert s_resp.status_code == 201
    tx_id = s_resp.json()["transaction_id"]

    # A. Schema validation failure
    bad_schema = await ondc_client.post(
        "/api/v1/ondc/callbacks/on_search",
        content=b'{"not_beckn": true}',
        headers={"Content-Type": "application/json"},
    )
    assert bad_schema.status_code == 200
    assert bad_schema.json()["message"]["ack"]["status"] == "NACK"
    assert bad_schema.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"

    # B. Invalid Ed25519 signature injected via simulator fault
    bad_sig_search = await ondc_client.post(
        "/api/v1/ondc/search",
        json={
            "user_id": user_id,
            "query": "all",
            "simulation": {"invalid_signature_bpp_ids": ["bpp.bharat-electronics.ondc.sim"]},
        },
    )
    assert bad_sig_search.status_code == 201
    bs_data = bad_sig_search.json()
    assert bs_data["sellers_responded"] == 2
    assert any(f["reason_code"] == "INVALID_SIGNATURE" for f in bs_data["sellers_failed"])

    # C. Timestamp skew > 300s rejected
    old_ts = (datetime.now(UTC) - timedelta(minutes=15)).isoformat().replace("+00:00", "Z")
    skew_payload = {
        "context": {
            "domain": "ONDC:RET10",
            "country": "IND",
            "city": "std:080",
            "action": "on_confirm",
            "core_version": "1.2.0",
            "bap_id": "buyer-app.agentic-commerce.local",
            "bap_uri": "http://127.0.0.1:8000/api/v1/ondc/callbacks",
            "bpp_id": "bpp.bharat-electronics.ondc.sim",
            "bpp_uri": "http://127.0.0.1:8000/api/v1/ondc/sim/bharat-electronics",
            "transaction_id": tx_id,
            "message_id": f"msg-skew-{uuid.uuid4().hex[:8]}",
            "timestamp": old_ts,
            "ttl": "PT30S",
        },
        "message": {"order": {"id": "FAKE"}},
    }
    skew_resp = await ondc_client.post(
        "/api/v1/ondc/callbacks/on_confirm",
        json=skew_payload,
    )
    assert skew_resp.json()["message"]["ack"]["status"] == "NACK"
    assert skew_resp.json()["error"]["code"] == "TIMESTAMP_SKEW_EXCEEDED"

    # D. Validly signed OUT-OF-ORDER on_confirm while tx is in SEARCH_RECEIVED -> NACK + DLQ!
    sk_b64, _ = derive_deterministic_keypair("bpp.bharat-electronics.ondc.sim:bpp-bharat-k1")
    ooo_payload = {
        "context": {
            "domain": "ONDC:RET10",
            "country": "IND",
            "city": "std:080",
            "action": "on_confirm",
            "core_version": "1.2.0",
            "bap_id": "buyer-app.agentic-commerce.local",
            "bap_uri": "http://127.0.0.1:8000/api/v1/ondc/callbacks",
            "bpp_id": "bpp.bharat-electronics.ondc.sim",
            "bpp_uri": "http://127.0.0.1:8000/api/v1/ondc/sim/bharat-electronics",
            "transaction_id": tx_id,
            "message_id": f"msg-ooo-{uuid.uuid4().hex[:8]}",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "ttl": "PT30S",
        },
        "message": {"order": {"id": "PREMATURE-ORDER"}},
    }
    raw_ooo = json.dumps(ooo_payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ooo_auth = create_beckn_authorization_header(
        raw_body=raw_ooo,
        subscriber_id="bpp.bharat-electronics.ondc.sim",
        unique_key_id="bpp-bharat-k1",
        private_key_b64=sk_b64,
    )
    ooo_resp = await ondc_client.post(
        "/api/v1/ondc/callbacks/on_confirm",
        content=raw_ooo,
        headers={"Content-Type": "application/json", "Authorization": ooo_auth},
    )
    assert ooo_resp.status_code == 200
    assert ooo_resp.json()["message"]["ack"]["status"] == "NACK"
    assert ooo_resp.json()["error"]["code"] == "OUT_OF_ORDER_CALLBACK"

    dlqs = (
        (
            await ondc_db.execute(
                select(OndcDeadLetter).where(OndcDeadLetter.transaction_id == tx_id)
            )
        )
        .scalars()
        .all()
    )
    reasons = {d.reason_code for d in dlqs}
    assert "OUT_OF_ORDER_CALLBACK" in reasons
    assert "TIMESTAMP_SKEW_EXCEEDED" in reasons


@pytest.mark.asyncio
async def test_4_seller_timeout_retries_partial_failure_and_price_stock_drift(
    ondc_client: AsyncClient,
    ondc_db: AsyncSession,
) -> None:
    """Test seller timeout retries + DLQ, partial seller failure, price drift & stock depletion."""
    user_id, _ = await _get_two_users(ondc_client)

    s_resp = await ondc_client.post(
        "/api/v1/ondc/search",
        json={"user_id": user_id, "query": "all"},
    )
    search = s_resp.json()
    tx_id = search["transaction_id"]
    by_bpp: dict[str, dict] = {}
    for off in search["offers"]:
        by_bpp.setdefault(off["bpp_id"], off)
    chosen = list(by_bpp.values())[:2]
    _bpp1, bpp2 = chosen[0]["bpp_id"], chosen[1]["bpp_id"]

    # A. Seller timeout on bpp2 while bpp1 succeeds -> PARTIALLY_FAILED + DLQ with retry_attempts=2
    sel_partial = await ondc_client.post(
        "/api/v1/ondc/select",
        json={
            "user_id": user_id,
            "transaction_id": tx_id,
            "items": [
                {
                    "bpp_id": o["bpp_id"],
                    "provider_id": o["provider_id"],
                    "item_id": o["item_id"],
                    "fulfillment_id": o["fulfillment_id"],
                    "quantity": 1,
                }
                for o in chosen
            ],
            "simulation": {"timeout_bpp_ids": [bpp2], "price_drift_inr": "120.00"},
        },
    )
    assert sel_partial.status_code == 200
    sp = sel_partial.json()
    assert sp["lifecycle_state"] == "PARTIALLY_FAILED"
    assert len(sp["partial_seller_failures"]) == 1
    assert sp["partial_seller_failures"][0]["reason_code"] == "SELLER_TIMEOUT"
    assert sp["partial_seller_failures"][0]["retry_attempts"] == 2
    assert sp["seller_quotes"][0]["price_changed"] is True

    # B. Stock depletion blocks init
    s2 = (
        await ondc_client.post("/api/v1/ondc/search", json={"user_id": user_id, "query": "all"})
    ).json()
    off0 = s2["offers"][0]
    sel_oos = await ondc_client.post(
        "/api/v1/ondc/select",
        json={
            "user_id": user_id,
            "transaction_id": s2["transaction_id"],
            "items": [
                {
                    "bpp_id": off0["bpp_id"],
                    "provider_id": off0["provider_id"],
                    "item_id": off0["item_id"],
                    "fulfillment_id": off0["fulfillment_id"],
                    "quantity": 1,
                }
            ],
            "simulation": {"stock_override": 0},
        },
    )
    assert sel_oos.status_code == 200
    assert sel_oos.json()["has_blocking_issues"] is True
    init_blocked = await ondc_client.post(
        "/api/v1/ondc/init",
        json={"user_id": user_id, "transaction_id": s2["transaction_id"]},
    )
    assert init_blocked.status_code == 409

    # C. Live DB price drift between init and confirm is blocked deterministically
    s3 = (
        await ondc_client.post("/api/v1/ondc/search", json={"user_id": user_id, "query": "all"})
    ).json()
    off3 = s3["offers"][0]
    await ondc_client.post(
        "/api/v1/ondc/select",
        json={
            "user_id": user_id,
            "transaction_id": s3["transaction_id"],
            "items": [
                {
                    "bpp_id": off3["bpp_id"],
                    "provider_id": off3["provider_id"],
                    "item_id": off3["item_id"],
                    "fulfillment_id": off3["fulfillment_id"],
                    "quantity": 1,
                }
            ],
        },
    )
    init3 = await ondc_client.post(
        "/api/v1/ondc/init",
        json={"user_id": user_id, "transaction_id": s3["transaction_id"]},
    )
    assert init3.status_code == 200

    # Mutate live ProductPrice in PostgreSQL before confirm
    price_row = (
        await ondc_db.execute(
            select(ProductPrice).where(
                ProductPrice.product_variant_id == uuid.UUID(off3["product_variant_id"]),
                ProductPrice.merchant_id == uuid.UUID(off3["merchant_id"]),
            )
        )
    ).scalar_one()
    original_price = price_row.selling_price
    original_mrp = price_row.mrp
    price_row.selling_price = original_price + Decimal("300.00")
    if price_row.mrp < price_row.selling_price:
        price_row.mrp = price_row.selling_price + Decimal("100.00")
    await ondc_db.commit()
    try:
        drift_confirm = await ondc_client.post(
            "/api/v1/ondc/confirm",
            json={
                "user_id": user_id,
                "transaction_id": s3["transaction_id"],
                "idempotency_key": f"idem-drift-{uuid.uuid4().hex[:8]}",
                "explicit_user_confirmation": True,
                "confirmation_actor": "USER",
            },
        )
        assert drift_confirm.status_code == 409
        assert "Live price changed" in str(drift_confirm.json())
    finally:
        price_row.selling_price = original_price
        price_row.mrp = original_mrp
        await ondc_db.commit()


@pytest.mark.asyncio
async def test_5_user_ownership_mcp_tools_and_langgraph_advisory_node(
    ondc_client: AsyncClient,
    ondc_db: AsyncSession,
) -> None:
    """Verify cross-user ownership denial, read-only MCP tools, and LangGraph advisory routing."""
    user1, user2 = await _get_two_users(ondc_client)

    s_resp = await ondc_client.post(
        "/api/v1/ondc/search",
        json={"user_id": user1, "query": "all"},
    )
    tx_id = s_resp.json()["transaction_id"]

    # User 2 cannot inspect or mutate User 1's ONDC transaction
    forbidden_get = await ondc_client.get(f"/api/v1/ondc/transactions/{tx_id}?user_id={user2}")
    assert forbidden_get.status_code == 403
    assert forbidden_get.json()["error_code"] == "ONDC_TRANSACTION_OWNERSHIP_DENIED"

    # Verify Step 11 MCP tools are read-only and NO confirm/payment MCP tool is exposed
    for tool_name in ("ondc_search_offers", "ondc_explain_transaction", "ondc_network_health"):
        assert tool_name in MCP_TOOL_REGISTRY
        assert MCP_TOOL_REGISTRY[tool_name].mutating is False
    assert "ondc_confirm_order" not in MCP_TOOL_REGISTRY

    # Verify LangGraph routes ONDC queries to advisory node without creating any order
    before_orders = (await ondc_db.execute(select(func.count(Order.id)))).scalar_one()
    chat_resp = await ondc_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": user1,
            "session_id": str(uuid.uuid4()),
            "message": "Search ONDC sellers for running shoes",
            "language": "en",
        },
    )
    assert chat_resp.status_code == 200
    chat = chat_resp.json()
    assert chat["intent"] == "ONDC_DISCOVERY"
    assert chat["agent"] == "ondc_advisory"
    assert "NOT inventory reservations" in chat["message"]
    after_orders = (await ondc_db.execute(select(func.count(Order.id)))).scalar_one()
    assert after_orders == before_orders

    # Verify protocol messages were persisted cleanly
    msg_count = (
        await ondc_db.execute(
            select(func.count(OndcProtocolMessage.id)).where(
                OndcProtocolMessage.transaction_id == tx_id
            )
        )
    ).scalar_one()
    tx_count = (
        await ondc_db.execute(
            select(func.count(OndcTransaction.id)).where(OndcTransaction.transaction_id == tx_id)
        )
    ).scalar_one()
    assert tx_count == 1
    assert msg_count >= 2
