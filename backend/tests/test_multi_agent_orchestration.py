from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.users.models import User
from app.main import create_app
from app.modules.multi_agent_orchestrator.tools import (
    MCP_TOOL_REGISTRY,
    invoke_mcp_tool,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
AGENTS_TEST_DB = "agentic_commerce_agents_test"


def _replace_db_name(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def agents_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db_name(base_settings.database_url, "postgres")
    test_url = _replace_db_name(base_settings.database_url, AGENTS_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(
                text(f"SELECT 1 FROM pg_database WHERE datname = '{AGENTS_TEST_DB}'")
            )
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{AGENTS_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {AGENTS_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {AGENTS_TEST_DB}"))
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
                f"WHERE datname = '{AGENTS_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {AGENTS_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def agent_client(agents_test_db_url: str) -> AsyncIterator[AsyncClient]:
    """AsyncClient running in explicit deterministic demo mode (no LLM keys)."""
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=agents_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        anthropic_api_key="",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


@pytest_asyncio.fixture
async def agent_session(agents_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(agents_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def seeded_user_id(agent_session: AsyncSession) -> uuid.UUID:
    user = (
        await agent_session.execute(select(User).where(User.email == "aarav.sharma@example.in"))
    ).scalar_one()
    return user.id


@pytest.mark.asyncio
async def test_1_2_3_11_product_search_intent_routing_db_retrieval_and_demo_mode(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    session_id = str(uuid.uuid4())
    resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": session_id,
            "message": "I need running shoes under ₹2,500, size 9.",
            "language": "en",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # 1. Product search intent detection
    assert body["intent"] == "PRODUCT_SEARCH"
    # 2. Product discovery routing
    assert body["agent"] == "product_discovery"
    assert body["execution_status"] == "COMPLETED"
    # 11. Explicit deterministic demo mode (never pretends to be live LLM)
    assert body["mode"] == "deterministic_demo"
    assert "Deterministic Demo Mode" in body["message"]
    # 3. Actual PostgreSQL product search under ₹2,500 in size 9
    assert len(body["products"]) >= 1
    assert len(body["products"]) <= 5
    for p in body["products"]:
        assert Decimal(str(p["selling_price"])) <= Decimal("2500.00")
        assert "9" in (p["size"] or "")
        assert p["available_quantity"] > 0


@pytest.mark.asyncio
async def test_4_product_comparison_agent(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Compare Nike Pegasus and Puma Velocity",
            "language": "en",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["intent"] == "PRODUCT_COMPARISON"
    assert body["agent"] == "product_comparison"
    assert body["comparison"] is not None
    assert body["comparison"]["compared_count"] == 2
    for item in body["comparison"]["items"]:
        assert len(item["pros"]) >= 1
        assert len(item["cons"]) >= 1
        assert Decimal(str(item["best_price_inr"])) > Decimal("0")


@pytest.mark.asyncio
async def test_5_6_user_preference_retrieval_and_persistence(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    # 5. Retrieve existing saved preferences
    get_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "What are my saved preferences?",
            "language": "en",
        },
    )
    assert get_resp.status_code == 200, get_resp.text
    assert get_resp.json()["intent"] == "USER_MEMORY"
    assert get_resp.json()["agent"] == "user_memory"
    assert "UK 9" in get_resp.json()["message"]

    # 6. Persist updated preferences in PostgreSQL
    save_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Remember my shoe size is UK 8 and I prefer Adidas and Sony under 12000",
            "language": "en",
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    assert save_resp.json()["agent"] == "user_memory"
    assert "UK 8" in save_resp.json()["message"]

    # Verify PostgreSQL user record actually reflects the saved preferences
    user_api = await agent_client.get(f"/api/v1/users/{seeded_user_id}")
    assert user_api.status_code == 200
    prefs = user_api.json()["preferences"]
    assert prefs["shoe_size"] == "UK 8"
    assert "Adidas" in prefs["preferred_brands"]
    assert Decimal(prefs["budget_max_inr"]) == Decimal("12000.00")


@pytest.mark.asyncio
async def test_7_cart_tools_and_shopping_cart_agent(
    agent_client: AsyncClient,
    agent_session: AsyncSession,
    seeded_user_id: uuid.UUID,
) -> None:
    # Verify all 46 MCP tools (Steps 3:11 + 5:5 + 6:11 + 7:8 + 8:2 + 9:2 + 10:4 + 11:3)
    assert len(MCP_TOOL_REGISTRY) == 46
    for spec in MCP_TOOL_REGISTRY.values():
        schema = spec.to_mcp_schema()
        assert "inputSchema" in schema and "outputSchema" in schema

    # Add product via Shopping Cart Agent chat
    add_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Add Campus running shoes to my cart",
            "language": "en",
        },
    )
    assert add_resp.status_code == 200, add_resp.text
    add_body = add_resp.json()
    assert add_body["intent"] == "CART_MANAGEMENT"
    assert add_body["agent"] == "shopping_cart"
    assert add_body["cart"] is not None
    assert len(add_body["cart"]["items"]) >= 1
    item_id = add_body["cart"]["items"][0]["id"]

    # Update cart quantity via MCP tool directly
    upd_out, _ = await invoke_mcp_tool(
        agent_session,
        "update_cart_quantity",
        {"item_id": item_id, "quantity": 2},
    )
    assert upd_out["items"][0]["quantity"] == 2
    assert Decimal(upd_out["gst_amount"]) > Decimal("0")

    # Remove item via MCP tool
    rem_out, _ = await invoke_mcp_tool(
        agent_session,
        "remove_from_cart",
        {"item_id": item_id},
    )
    assert all(i["id"] != item_id for i in rem_out["items"])


@pytest.mark.asyncio
async def test_8_customer_support_routing_ticket_and_safe_refund_guardrail(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    # Order status lookup
    status_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Where is my order ORD-DEMO-2026-0001?",
            "language": "en",
        },
    )
    assert status_resp.status_code == 200, status_resp.text
    assert status_resp.json()["intent"] == "CUSTOMER_SUPPORT"
    assert status_resp.json()["agent"] == "customer_support"
    assert "ORD-DEMO-2026-0001" in status_resp.json()["message"]

    # Cancellation / refund request prepares PENDING request only (no automatic payout)
    cancel_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Please cancel my order ORD-DEMO-2026-0001",
            "language": "en",
        },
    )
    assert cancel_resp.status_code == 200, cancel_resp.text
    cancel_body = cancel_resp.json()
    assert cancel_body["agent"] == "customer_support"
    assert "authorization" in cancel_body["message"].lower()

    # Support ticket creation
    ticket_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "Create a support ticket for damaged box on my order",
            "language": "en",
        },
    )
    assert ticket_resp.status_code == 200, ticket_resp.text
    assert "TKT-" in ticket_resp.json()["message"]


@pytest.mark.asyncio
async def test_9_invalid_user_input_validation(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    # Empty message -> 422
    bad_empty = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "",
            "language": "en",
        },
    )
    assert bad_empty.status_code == 422

    # Unknown extra field -> 422
    bad_extra = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": str(uuid.uuid4()),
            "message": "hello",
            "unexpected_param": True,
        },
    )
    assert bad_extra.status_code == 422

    # Non-existent user UUID -> 404
    missing_user = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
            "message": "show running shoes",
            "language": "en",
        },
    )
    assert missing_user.status_code == 404


@pytest.mark.asyncio
async def test_10_live_llm_mode_success_and_provider_failure_handling(
    agents_test_db_url: str,
    seeded_user_id: uuid.UUID,
) -> None:
    live_settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=agents_test_db_url,
        litellm_default_model="openai/gpt-4o-mini",
        litellm_fallback_models=["gemini/gemini-2.0-flash"],
        openai_api_key="sk-test-dummy-key",
        gemini_api_key="gemini-test-dummy-key",
    )
    app = create_app(settings=live_settings)

    # 10a. Simulated provider failure across primary + fallback
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            with patch(
                "app.modules.multi_agent_orchestrator.llm.litellm.acompletion",
                new=AsyncMock(side_effect=RuntimeError("Upstream 503 provider outage")),
            ):
                fail_resp = await ac.post(
                    "/api/v1/agents/chat",
                    json={
                        "user_id": str(seeded_user_id),
                        "session_id": str(uuid.uuid4()),
                        "message": "Find headphones under 5000",
                        "language": "en",
                    },
                )
            assert fail_resp.status_code == 200, fail_resp.text
            fail_body = fail_resp.json()
            assert fail_body["execution_status"] == "FAILED"
            assert len(fail_body["errors"]) >= 1
            assert "openai/gpt-4o-mini" in fail_body["errors"][0]
            assert "gemini/gemini-2.0-flash" in fail_body["errors"][0]

            # 10b. Live mode success with structured JSON output and token telemetry
            mock_completion = SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=(
                                '{"intent": "PRODUCT_SEARCH", "entities": '
                                '{"query": "earbuds", "max_price": 4000}}'
                            )
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=110, completion_tokens=32, total_tokens=142),
            )
            with patch(
                "app.modules.multi_agent_orchestrator.llm.litellm.acompletion",
                new=AsyncMock(return_value=mock_completion),
            ):
                ok_resp = await ac.post(
                    "/api/v1/agents/chat",
                    json={
                        "user_id": str(seeded_user_id),
                        "session_id": str(uuid.uuid4()),
                        "message": "Show wireless earbuds under 4000",
                        "language": "en",
                    },
                )
            assert ok_resp.status_code == 200, ok_resp.text
            ok_body = ok_resp.json()
            assert ok_body["mode"] == "live_llm"
            assert ok_body["model_provider"] == "openai"
            assert ok_body["intent"] == "PRODUCT_SEARCH"
            assert ok_body["agent"] == "product_discovery"
            assert len(ok_body["products"]) >= 1

            # Verify token usage persisted to agent_executions
            exec_res = await ac.get(f"/api/v1/agents/executions/{ok_body['execution_id']}")
            assert exec_res.status_code == 200
            assert exec_res.json()["total_tokens"] == 142


@pytest.mark.asyncio
async def test_12_execution_logging_session_history_health_and_feedback(
    agent_client: AsyncClient,
    seeded_user_id: uuid.UUID,
) -> None:
    session_id = str(uuid.uuid4())
    chat_resp = await agent_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(seeded_user_id),
            "session_id": session_id,
            "message": "Find headphones under 30000",
            "language": "en",
        },
    )
    assert chat_resp.status_code == 200
    execution_id = chat_resp.json()["execution_id"]

    # Execution detail endpoint
    exec_resp = await agent_client.get(f"/api/v1/agents/executions/{execution_id}")
    assert exec_resp.status_code == 200
    exec_data = exec_resp.json()
    assert exec_data["agent_name"] == "product_discovery"
    assert exec_data["status"] == "COMPLETED"
    assert len(exec_data["steps"]) >= 2
    assert any(tc["tool_name"] == "search_catalog" for tc in exec_data["tool_calls"])

    # Session history endpoint
    sess_resp = await agent_client.get(f"/api/v1/agents/sessions/{session_id}")
    assert sess_resp.status_code == 200
    sess_data = sess_resp.json()
    assert len(sess_data["messages"]) >= 2
    assert len(sess_data["executions"]) >= 1

    # Agents health endpoint
    health_resp = await agent_client.get("/api/v1/agents/health")
    assert health_resp.status_code == 200
    h_data = health_resp.json()
    assert h_data["status"] == "healthy"
    assert h_data["langgraph_compiled"] is True
    assert len(h_data["mcp_ready_tools"]) == 46

    # Feedback endpoint
    fb_resp = await agent_client.post(
        "/api/v1/agents/feedback",
        json={
            "execution_id": execution_id,
            "user_id": str(seeded_user_id),
            "rating": 5,
            "helpful": True,
            "comment": "Accurate INR product results!",
        },
    )
    assert fb_resp.status_code == 201
    assert fb_resp.json()["rating"] == 5
