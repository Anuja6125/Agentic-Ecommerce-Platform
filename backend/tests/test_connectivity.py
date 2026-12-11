from __future__ import annotations

import os

import pytest
from httpx import AsyncClient

RUN_INTEGRATION = os.getenv("RUN_INFRA_TESTS", "0") == "1"


@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_INTEGRATION,
    reason="Set RUN_INFRA_TESTS=1 when PostgreSQL (pgvector) and Redis are running.",
)
async def test_postgresql_pgvector_and_redis_readiness(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    pg = body["dependencies"]["postgresql"]
    assert pg["status"] == "healthy"
    assert pg["pgvector_enabled"] is True
    assert set(pg["schemas"]) == {
        "catalog",
        "commerce",
        "gateway",
        "ledger",
        "memory",
        "payments",
    }
    assert body["dependencies"]["redis"]["status"] == "healthy"


@pytest.mark.asyncio
@pytest.mark.skipif(
    not RUN_INTEGRATION,
    reason="Set RUN_INFRA_TESTS=1 when Redis is running.",
)
async def test_gateway_session_roundtrip_in_redis(client: AsyncClient) -> None:
    create_res = await client.post(
        "/api/v1/gateway/sessions",
        json={"channel": "web", "locale": "hi-IN", "user_ref": "usr_test_01"},
    )
    assert create_res.status_code == 201
    created = create_res.json()
    assert created["persisted_in_redis"] is True

    fetch_res = await client.get(f"/api/v1/gateway/sessions/{created['session_id']}")
    assert fetch_res.status_code == 200
    assert fetch_res.json()["session_id"] == created["session_id"]
    assert fetch_res.json()["locale"] == "hi-IN"
