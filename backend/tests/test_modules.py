from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected_module_id"),
    [
        ("/api/v1/gateway/status", "omnichannel_gateway"),
        ("/api/v1/multimodal/status", "indic_voice_multimodal"),
        ("/api/v1/orchestrator/status", "multi_agent_orchestrator"),
        ("/api/v1/memory/status", "user_memory"),
        ("/api/v1/catalog/status", "hybrid_catalog_search"),
        ("/api/v1/commerce-mcp/status", "commerce_execution_mcp"),
        ("/api/v1/cart-ledger/status", "guardrail_cart_ledger"),
        ("/api/v1/payments/status", "payment_settlement"),
    ],
)
async def test_all_module_status_endpoints(
    client: AsyncClient, path: str, expected_module_id: str
) -> None:
    response = await client.get(path)
    assert response.status_code == 200
    body = response.json()
    assert body["module"]["module_id"] == expected_module_id


@pytest.mark.asyncio
async def test_indic_multimodal_normalizes_hinglish_and_devanagari(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/multimodal/normalize",
        json={"text": "  मुझे running shoes चाहिए under 3000  "},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["detected_script"] == "mixed"
    assert body["inferred_locale"] == "hi-IN"
    assert body["normalized_text"] == "मुझे running shoes चाहिए under 3000"


@pytest.mark.asyncio
async def test_langgraph_orchestrator_routes_intents(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/orchestrator/route-preview",
        json={"session_id": "sess_demo_001", "utterance": "Compare Sony and Boat earbuds"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["detected_intent"] == "comparison"
    assert body["target_agent_node"] == "comparison_agent"
    assert body["llm_invoked"] is False
    assert "intent_router" in body["graph_nodes_executed"]


@pytest.mark.asyncio
async def test_deterministic_guardrail_approves_and_rejects_carts(
    client: AsyncClient,
) -> None:
    approved_res = await client.post(
        "/api/v1/cart-ledger/guardrails/evaluate",
        json={
            "session_id": "sess_demo_001",
            "currency": "INR",
            "budget_ceiling_inr": "5000.00",
            "items": [
                {
                    "merchant_id": "m_croma",
                    "sku": "SKU-001",
                    "quantity": 2,
                    "unit_price_inr": "1499.50",
                }
            ],
        },
    )
    assert approved_res.status_code == 200
    approved = approved_res.json()
    assert approved["approved"] is True
    assert approved["computed_total_inr"] == "2999.00"
    assert approved["violations"] == []

    rejected_res = await client.post(
        "/api/v1/cart-ledger/guardrails/evaluate",
        json={
            "session_id": "sess_demo_001",
            "currency": "INR",
            "budget_ceiling_inr": "2000.00",
            "items": [
                {
                    "merchant_id": "m_croma",
                    "sku": "SKU-001",
                    "quantity": 12,
                    "unit_price_inr": "500.00",
                }
            ],
        },
    )
    assert rejected_res.status_code == 200
    rejected = rejected_res.json()
    assert rejected["approved"] is False
    rule_ids = {v["rule_id"] for v in rejected["violations"]}
    assert "MAX_SKU_QUANTITY_CAP" in rule_ids
    assert "USER_BUDGET_CEILING" in rule_ids


@pytest.mark.asyncio
async def test_upi_vpa_syntax_validation(client: AsyncClient) -> None:
    valid_res = await client.post(
        "/api/v1/payments/upi/validate-vpa",
        json={"vpa": "shopper.india@okhdfcbank", "idempotency_key": "idem_2026_0001"},
    )
    assert valid_res.status_code == 200
    valid = valid_res.json()
    assert valid["syntax_valid"] is True
    assert valid["psp_handle"] == "okhdfcbank"
    assert valid["live_psp_verification"] == "not_configured"


@pytest.mark.asyncio
async def test_strict_validation_error_format(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/catalog/search/plan",
        json={"query": "shoes", "unexpected_field": True},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert body["request_id"]
