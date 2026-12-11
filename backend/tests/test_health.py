from __future__ import annotations

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.asyncio
async def test_liveness_probe(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "alive"
    assert body["aws_region"] == "ap-south-1"
    assert "X-Request-ID" in response.headers


@pytest.mark.asyncio
async def test_system_health_lists_all_eight_modules(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["architecture"] == "modular_monolith"
    assert body["module_count"] == 8
    module_ids = [module["module_id"] for module in body["modules"]]
    assert module_ids == [
        "omnichannel_gateway",
        "indic_voice_multimodal",
        "multi_agent_orchestrator",
        "user_memory",
        "hybrid_catalog_search",
        "commerce_execution_mcp",
        "guardrail_cart_ledger",
        "payment_settlement",
    ]


@pytest.mark.asyncio
async def test_openapi_schema_is_published(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert "/health/live" in schema["paths"]
    assert "/health/ready" in schema["paths"]
    assert "/api/v1/cart-ledger/guardrails/evaluate" in schema["paths"]
    assert len(schema["tags"]) == 9


@pytest.mark.asyncio
async def test_cors_preflight_allows_configured_frontend(client: AsyncClient) -> None:
    response = await client.options(
        "/health/live",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_production_safety_blocks_demo_credentials_and_simulators() -> None:
    """Step 13: Production config must reject demo passwords, localhost DB, and simulators."""
    with pytest.raises(ValidationError, match="Unsafe production configuration blocked"):
        Settings(app_env="production")

    # Hardened AWS Mumbai RDS + TLS + OIDC auth + non-simulator production config succeeds
    prod = Settings(
        app_env="production",
        database_url="postgresql+asyncpg://agentic_admin:StrongRdsSecret!99@pg.ap-south-1.internal:5432/agentic_commerce",
        db_ssl_mode="require",
        cors_origins=["https://shop.example.in"],
        payment_sandbox_enabled=False,
        payment_default_provider="razorpay_test",
        ondc_env="production",
        ops_api_key="prod-rotated-ops-key",
        internal_tracking_api_key="prod-rotated-tracking-key",
        sandbox_payment_webhook_secret="prod-rotated-webhook-secret",
        auth_mode="oidc_jwt",
        demo_auth_jwt_secret="prod-rotated-signing-secret-32bytes!",
        require_authenticated_shopper=True,
    )
    assert prod.app_env == "production"
    assert prod.db_ssl_mode == "require"
    assert prod.auth_mode == "oidc_jwt"
