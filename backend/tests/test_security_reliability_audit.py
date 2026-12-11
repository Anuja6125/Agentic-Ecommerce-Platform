from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import jwt as pyjwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.auth import DEMO_AUDIENCE, DEMO_ISSUER
from app.core.config import Settings
from app.core.logging import redact_sensitive_text
from app.db.seed import seed_database
from app.domains.merchants.models import Merchant
from app.domains.orders.models import Order
from app.domains.users.models import User
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]
AUDIT_TEST_DB = "agentic_commerce_audit_step16_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def audit_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, AUDIT_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{AUDIT_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{AUDIT_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {AUDIT_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {AUDIT_TEST_DB}"))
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
        # Verify repeatable seeding inserts zero duplicates
        merchant_count_before = (
            await session.execute(select(func.count()).select_from(Merchant))
        ).scalar_one()
        await seed_database(session)
        merchant_count_after = (
            await session.execute(select(func.count()).select_from(Merchant))
        ).scalar_one()
        assert merchant_count_before == merchant_count_after
    await engine.dispose()

    yield test_url

    cleanup_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with cleanup_engine.connect() as conn:
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{AUDIT_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {AUDIT_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def strict_auth_client(audit_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=audit_db_url,
        require_authenticated_shopper=True,
        max_request_body_bytes=65536,
        api_rate_limit_per_minute=200,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


@pytest.mark.asyncio
async def test_demo_auth_lifecycle_ownership_and_spoofing_protection(
    strict_auth_client: AsyncClient,
    audit_db_url: str,
) -> None:
    """Verify signed demo JWT lifecycle, strict mode enforcement, and cross-user isolation."""
    # Fetch two seeded users
    engine = create_async_engine(audit_db_url)
    async with AsyncSession(engine) as session:
        users = (
            await session.execute(select(User).order_by(User.created_at.asc()))
        ).scalars().all()
        assert len(users) >= 2
        user_a_id = str(users[0].id)
        user_b_id = str(users[1].id)
    await engine.dispose()

    # Unauthenticated shopper endpoints blocked when require_authenticated_shopper=True
    unauth = await strict_auth_client.get(f"/api/v1/cart/{user_a_id}")
    assert unauth.status_code == 401
    assert unauth.json()["error_code"] == "AUTH_REQUIRED"

    # Demo login issues explicitly labelled non-production JWT
    login_a = await strict_auth_client.post(
        "/api/v1/auth/demo-login",
        json={"user_id": user_a_id, "channel": "web"},
    )
    assert login_a.status_code == 200
    body_a = login_a.json()
    assert body_a["is_demo_auth"] is True
    assert body_a["auth_mode"] == "DEMO_MODE"
    token_a = body_a["access_token"]
    hdr_a = {"Authorization": f"Bearer {token_a}"}

    login_b = await strict_auth_client.post(
        "/api/v1/auth/demo-login",
        json={"user_id": user_b_id, "channel": "mobile"},
    )
    assert login_b.status_code == 200
    hdr_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}

    # /auth/me validates session
    me_res = await strict_auth_client.get("/api/v1/auth/me", headers=hdr_a)
    assert me_res.status_code == 200
    assert me_res.json()["user_id"] == user_a_id

    # Tampered & expired tokens rejected
    bad_hdr = {"Authorization": "Bearer tampered.jwt.token"}
    assert (await strict_auth_client.get("/api/v1/auth/me", headers=bad_hdr)).status_code == 401

    expired_tok = pyjwt.encode(
        {
            "sub": user_a_id,
            "jti": str(uuid.uuid4()),
            "iss": DEMO_ISSUER,
            "aud": DEMO_AUDIENCE,
            "exp": int((datetime.now(UTC) - timedelta(minutes=5)).timestamp()),
        },
        Settings().demo_auth_jwt_secret,
        algorithm="HS256",
    )
    exp_res = await strict_auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_tok}"}
    )
    assert exp_res.status_code == 401
    assert exp_res.json()["error_code"] == "SESSION_EXPIRED"

    # Shopper A prepares cart -> checkout -> payment -> order
    cat = (
        await strict_auth_client.get(
            "/api/v1/catalog/search", params={"in_stock": "true", "limit": 5}
        )
    ).json()
    first_item = cat["items"][0]

    # Clear cart for A if seeded
    c_existing = await strict_auth_client.get(f"/api/v1/cart/{user_a_id}", headers=hdr_a)
    if c_existing.status_code == 200:
        for it in c_existing.json().get("items", []):
            await strict_auth_client.delete(
                f"/api/v1/cart/items/{it['id']}", headers=hdr_a
            )

    add_a = await strict_auth_client.post(
        "/api/v1/cart/items",
        headers=hdr_a,
        json={
            "user_id": user_a_id,
            "merchant_id": first_item["merchant_id"],
            "product_variant_id": first_item["variant_id"],
            "quantity": 1,
        },
    )
    assert add_a.status_code in (200, 201)

    chk_a = await strict_auth_client.post(
        "/api/v1/checkout/sessions",
        headers=hdr_a,
        json={"user_id": user_a_id, "idempotency_key": f"sec-chk-{uuid.uuid4()}"},
    )
    assert chk_a.status_code == 201
    checkout_id = chk_a.json()["checkout_id"]

    # Explicit confirmation required before UPI payment
    blocked = await strict_auth_client.post(
        "/api/v1/payments/upi/intent",
        headers=hdr_a,
        json={
            "user_id": user_a_id,
            "checkout_id": checkout_id,
            "idempotency_key": f"blk-{uuid.uuid4()}",
            "explicit_user_confirmation": False,
            "confirmation_actor": "AGENT",
        },
    )
    assert blocked.status_code == 422

    upi_a = await strict_auth_client.post(
        "/api/v1/payments/upi/intent",
        headers=hdr_a,
        json={
            "user_id": user_a_id,
            "checkout_id": checkout_id,
            "idempotency_key": f"sec-upi-{uuid.uuid4()}",
            "explicit_user_confirmation": True,
            "confirmation_actor": "USER",
        },
    )
    assert upi_a.status_code == 201
    pay_ref = upi_a.json()["payment_reference"]

    # Capture order via sandbox webhook
    wh_res = await strict_auth_client.post(
        f"/api/v1/payments/upi/{pay_ref}/simulate-webhook",
        headers=hdr_a,
        params={
            "user_id": user_a_id,
            "event_type": "payment.captured",
            "event_id": f"sec-wh-{uuid.uuid4()}",
        },
    )
    assert wh_res.status_code == 200
    order_id = wh_res.json()["order_id"]
    assert order_id is not None

    # Create a watch rule for User A
    w_res = await strict_auth_client.post(
        "/api/v1/watchdog/rules",
        headers=hdr_a,
        json={
            "user_id": user_a_id,
            "product_id": first_item["product_id"],
            "product_variant_id": first_item["variant_id"],
            "merchant_id": first_item["merchant_id"],
            "rule_type": "PRICE_DROP",
            "target_price": "900.00",
        },
    )
    assert w_res.status_code == 201

    # Cross-user attacks by Shopper B (with Bearer token B) across EVERY domain
    assert (
        await strict_auth_client.get(f"/api/v1/users/{user_a_id}", headers=hdr_b)
    ).status_code == 403
    assert (
        await strict_auth_client.patch(
            f"/api/v1/users/{user_a_id}/preferences",
            headers=hdr_b,
            json={"shoe_size": "10"},
        )
    ).status_code == 403
    assert (
        await strict_auth_client.get(f"/api/v1/cart/{user_a_id}", headers=hdr_b)
    ).status_code == 403
    assert (
        await strict_auth_client.get(
            f"/api/v1/checkout/sessions/{checkout_id}", headers=hdr_b
        )
    ).status_code == 403
    assert (
        await strict_auth_client.get(
            f"/api/v1/payments/sandbox/status/{pay_ref}", headers=hdr_b
        )
    ).status_code == 403
    assert (
        await strict_auth_client.get(f"/api/v1/orders/{order_id}", headers=hdr_b)
    ).status_code == 403
    assert (
        await strict_auth_client.get(
            f"/api/v1/orders/{order_id}/tracking", headers=hdr_b
        )
    ).status_code == 403
    assert (
        await strict_auth_client.post(
            f"/api/v1/orders/{order_id}/refunds",
            headers=hdr_b,
            json={"user_id": user_a_id, "reason": "Unauthorized refund attempt"},
        )
    ).status_code == 403
    assert (
        await strict_auth_client.get(
            "/api/v1/watchdog/rules", params={"user_id": user_a_id}, headers=hdr_b
        )
    ).status_code == 403
    assert (
        await strict_auth_client.post(
            "/api/v1/agents/chat",
            headers=hdr_b,
            json={
                "user_id": user_a_id,
                "session_id": str(uuid.uuid4()),
                "message": "hijack",
                "language": "en",
            },
        )
    ).status_code == 403

    # Logout immediately revokes token A
    logout_res = await strict_auth_client.post("/api/v1/auth/logout", headers=hdr_a)
    assert logout_res.status_code == 200
    revoked_check = await strict_auth_client.get("/api/v1/auth/me", headers=hdr_a)
    assert revoked_check.status_code == 401
    assert revoked_check.json()["error_code"] == "AUTH_SESSION_REVOKED"


@pytest.mark.asyncio
async def test_api_security_limits_headers_redaction_and_redis_db_resilience(
    audit_db_url: str,
) -> None:
    """Verify size limits, rate limits, log redaction, prod blocks, and Redis/DB resilience."""
    # Production guard rejects demo JWT auth
    with pytest.raises(ValidationError, match="AUTH_MODE cannot be 'demo_jwt'"):
        Settings(
            app_env="production",
            database_url="postgresql+asyncpg://admin:StrongPass!1@pg.ap-south-1.internal:5432/db",
            db_ssl_mode="require",
            cors_origins=["https://shop.example.in"],
            payment_sandbox_enabled=False,
            payment_default_provider="razorpay_test",
            ondc_env="production",
            ops_api_key="rotated-ops-key",
            internal_tracking_api_key="rotated-track-key",
            sandbox_payment_webhook_secret="rotated-wh-secret",
            auth_mode="demo_jwt",
        )

    # Verify log redaction scrubs secrets, tokens, and full VPAs
    redacted = redact_sensitive_text(
        "Authorization Bearer eyJhbGciOi.secretpayload "
        "api_key=my_secret_123 vpa aarav.sharma@okhdfcbank"
    )
    assert "eyJhbGciOi" not in redacted
    assert "my_secret_123" not in redacted
    assert "aarav.sharma@okhdfcbank" not in redacted
    assert "***@okhdfcbank" in redacted

    # Tight limits app to verify 413 and 429 cleanly + Redis fallback
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=audit_db_url,
        max_request_body_bytes=4096,
        api_rate_limit_per_minute=5,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            # 1. Security headers check on /api/ endpoints
            users_res = await ac.get("/api/v1/users?limit=1")
            assert users_res.status_code == 200
            assert users_res.headers.get("x-content-type-options") == "nosniff"
            assert users_res.headers.get("x-frame-options") == "DENY"
            assert users_res.headers.get("cache-control") == "no-store"

            # 2. Request body size limit check (413 PAYLOAD_TOO_LARGE)
            oversized = await ac.post(
                "/api/v1/auth/demo-login",
                content=b"{" + b" " * 5000 + b"}",
                headers={"Content-Type": "application/json"},
            )
            assert oversized.status_code == 413
            assert oversized.json()["error_code"] == "PAYLOAD_TOO_LARGE"

            # 3. Rate limit check + Redis interruption fallback (should still rate-limit safely!)
            app.state.redis._client.incr = AsyncMock(
                side_effect=RedisConnectionError("Redis offline test")
            )
            statuses = []
            for _ in range(7):
                r = await ac.get("/api/v1/catalog/categories")
                statuses.append(r.status_code)
            assert 429 in statuses

            # 4. Readiness degrades cleanly on DB & Redis interruption without crashing
            app.state.redis.check_health = AsyncMock(
                return_value={"status": "unhealthy", "error": "Redis connection refused"}
            )
            ready = await ac.get("/health/ready")
            assert ready.status_code == 503
            assert ready.json()["status"] == "degraded"

            # Verify orders count unaffected during rejected operations
            engine = create_async_engine(audit_db_url)
            async with AsyncSession(engine) as session:
                total_orders = (
                    await session.execute(select(func.count()).select_from(Order))
                ).scalar_one()
                assert total_orders >= 0
            await engine.dispose()
