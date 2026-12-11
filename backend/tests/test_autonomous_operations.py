from __future__ import annotations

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
from app.db.base import utc_now
from app.db.seed import seed_database
from app.domains.catalog.models import ProductVariant
from app.domains.merchants.models import Merchant
from app.domains.operations.models import AuditLog
from app.domains.orders.models import Order
from app.domains.payments.models import PaymentWebhook
from app.domains.users.models import User, UserConsent
from app.main import create_app
from app.modules.autonomous_ops.catalog_agent import CatalogMerchantOnboardingAgentService
from app.modules.autonomous_ops.finance_agent import FinanceFraudSentinelService
from app.modules.autonomous_ops.framework import AutonomousOpsFramework
from app.modules.autonomous_ops.growth_agent import GrowthMarginAgentService
from app.modules.autonomous_ops.ops_graph import AutonomousOpsLangGraph
from app.modules.autonomous_ops.sre_agent import SreDevOpsAgentService
from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
from app.modules.hybrid_catalog_search.ingestion import CatalogIngestionService
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY, invoke_mcp_tool

BACKEND_DIR = Path(__file__).resolve().parents[1]
OPS_TEST_DB = "agentic_commerce_ops_test"
OPS_KEY = "demo-ops-admin-key"


def _headers(role: str = "OPS_ADMIN", actor: str = "test-admin") -> dict[str, str]:
    return {
        "X-Ops-API-Key": OPS_KEY,
        "X-Ops-Role": role,
        "X-Ops-Actor": actor,
    }


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def ops_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, OPS_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{OPS_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{OPS_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {OPS_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {OPS_TEST_DB}"))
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
                f"WHERE datname = '{OPS_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {OPS_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def ops_client(ops_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=ops_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        ops_api_key=OPS_KEY,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def ops_db(ops_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(ops_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_1_2_16_auth_rbac_agent_registration_idempotency_and_kill_switches(
    ops_client: AsyncClient,
    ops_db: AsyncSession,
) -> None:
    # 16. Auth & RBAC enforcement
    unauth = await ops_client.get("/api/v1/ops/overview")
    assert unauth.status_code == 401

    viewer_mut = await ops_client.post(
        "/api/v1/ops/kill-switch",
        headers=_headers(role="OPS_VIEWER"),
        json={"enabled": True, "reason": "Viewer should be denied"},
    )
    assert viewer_mut.status_code == 403

    # 1. Agent registration (4 operations agents)
    ag_res = await ops_client.get("/api/v1/ops/agents", headers=_headers())
    assert ag_res.status_code == 200, ag_res.text
    agents = ag_res.json()
    assert len(agents) == 4
    names = {a["name"] for a in agents}
    assert names == {
        "sre_devops_agent",
        "catalog_merchant_onboarding_agent",
        "growth_margin_agent",
        "finance_fraud_sentinel",
    }

    # 2. Scheduled execution idempotency
    sched_key = f"sched-sre-{uuid.uuid4().hex[:8]}"
    run1 = await ops_client.post(
        "/api/v1/ops/agents/sre_devops_agent/run",
        headers=_headers("SRE_ENGINEER"),
        json={
            "trigger_type": "SCHEDULED",
            "trigger_reference": "cron:*/5",
            "idempotency_key": sched_key,
        },
    )
    assert run1.status_code == 200, run1.text
    assert run1.json()["status"] == "COMPLETED"
    assert run1.json()["idempotency_replayed"] is False

    run2 = await ops_client.post(
        "/api/v1/ops/agents/sre_devops_agent/run",
        headers=_headers("SRE_ENGINEER"),
        json={
            "trigger_type": "SCHEDULED",
            "trigger_reference": "cron:*/5",
            "idempotency_key": sched_key,
        },
    )
    assert run2.status_code == 200
    assert run2.json()["id"] == run1.json()["id"]
    assert run2.json()["idempotency_replayed"] is True

    # 5. Per-agent kill switch & Global kill switch
    pause_res = await ops_client.post(
        "/api/v1/ops/agents/sre_devops_agent/pause",
        headers=_headers("SRE_ENGINEER"),
        json={"reason": "Maintenance window"},
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["is_paused"] is True

    blocked_run = await ops_client.post(
        "/api/v1/ops/agents/sre_devops_agent/run",
        headers=_headers("SRE_ENGINEER"),
        json={"trigger_type": "MANUAL"},
    )
    assert blocked_run.status_code == 423
    assert blocked_run.json()["error_code"] == "AGENT_PAUSED"

    res_res = await ops_client.post(
        "/api/v1/ops/agents/sre_devops_agent/resume",
        headers=_headers("SRE_ENGINEER"),
    )
    assert res_res.status_code == 200
    assert res_res.json()["is_paused"] is False

    # Global kill switch blocks ALL ops agents
    ks_on = await ops_client.post(
        "/api/v1/ops/kill-switch",
        headers=_headers("OPS_ADMIN"),
        json={"enabled": True, "reason": "Emergency freeze"},
    )
    assert ks_on.status_code == 200
    assert ks_on.json()["global_kill_switch"] is True

    blocked_global = await ops_client.post(
        "/api/v1/ops/agents/growth_margin_agent/run",
        headers=_headers("GROWTH_OPS"),
        json={"trigger_type": "MANUAL"},
    )
    assert blocked_global.status_code == 423
    assert blocked_global.json()["error_code"] == "GLOBAL_KILL_SWITCH_ACTIVE"

    # Re-enable global operations
    ks_off = await ops_client.post(
        "/api/v1/ops/kill-switch",
        headers=_headers("OPS_ADMIN"),
        json={"enabled": False, "reason": "Freeze lifted"},
    )
    assert ks_off.status_code == 200
    assert ks_off.json()["global_kill_switch"] is False

    # Verify immutable AuditLog entries persisted
    audit_cnt = (
        await ops_db.execute(
            select(func.count(AuditLog.id)).where(
                AuditLog.action.in_(("GLOBAL_KILL_SWITCH_ENABLED", "OPS_AGENT_PAUSED"))
            )
        )
    ).scalar_one()
    assert audit_cnt >= 2


@pytest.mark.asyncio
async def test_3_4_sre_incident_detection_safe_remediation_and_approval_guardrails(
    ops_client: AsyncClient,
) -> None:
    # 3. Simulate HTTP 5xx spike -> P1 incident detected
    sim = await ops_client.post(
        "/api/v1/ops/sre/simulate-failure",
        headers=_headers("SRE_ENGINEER"),
        json={
            "failure_type": "HTTP_5XX_SPIKE",
            "component": "checkout_gateway",
            "error_count": 9,
            "latency_ms": 2400.0,
            "auto_run_sre": True,
        },
    )
    assert sim.status_code == 201, sim.text
    assert sim.json()["simulated"] is True

    inc_list = (await ops_client.get("/api/v1/ops/incidents", headers=_headers())).json()
    inc = next(i for i in inc_list["incidents"] if i["affected_component"] == "checkout_gateway")
    assert inc["severity"] == "P1"
    inc_id = inc["id"]

    # Acknowledge incident
    ack = await ops_client.post(
        f"/api/v1/ops/incidents/{inc_id}/acknowledge",
        headers=_headers("SRE_ENGINEER"),
        json={"notes": "On-call engineer investigating"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "ACKNOWLEDGED"

    # 4a. Safe automated remediation executes immediately
    safe_rem = await ops_client.post(
        f"/api/v1/ops/incidents/{inc_id}/remediate",
        headers=_headers("SRE_ENGINEER"),
        json={"action_type": "ACTIVATE_FALLBACK_PROVIDER"},
    )
    assert safe_rem.status_code == 200, safe_rem.text
    assert safe_rem.json()["status"] == "EXECUTED"
    assert safe_rem.json()["requires_human_approval"] is False

    # 4b. Forbidden shell/DB migration action rejected (422)
    bad_rem = await ops_client.post(
        f"/api/v1/ops/incidents/{inc_id}/remediate",
        headers=_headers("SRE_ENGINEER"),
        json={"action_type": "RUN_SHELL_MIGRATION"},
    )
    assert bad_rem.status_code == 422
    assert bad_rem.json()["error_code"] == "FORBIDDEN_REMEDIATION_ACTION"

    # 4c. High-impact / destructive remediation requires human approval
    hi_rem = await ops_client.post(
        f"/api/v1/ops/incidents/{inc_id}/remediate",
        headers=_headers("SRE_ENGINEER"),
        json={"action_type": "RECOMMEND_DEPLOYMENT_ROLLBACK"},
    )
    assert hi_rem.status_code == 200, hi_rem.text
    assert hi_rem.json()["status"] == "AWAITING_APPROVAL"
    assert hi_rem.json()["requires_human_approval"] is True
    approval_id = hi_rem.json()["approval_id"]
    assert approval_id is not None

    # Approve via Human Governance endpoint
    apr_res = await ops_client.post(
        f"/api/v1/ops/approvals/{approval_id}/approve",
        headers=_headers("OPS_ADMIN", "sre-lead"),
        json={"notes": "Verified rollback plan"},
    )
    assert apr_res.status_code == 200
    assert apr_res.json()["status"] == "APPROVED"

    # Resolve incident
    res_inc = await ops_client.post(
        f"/api/v1/ops/incidents/{inc_id}/resolve",
        headers=_headers("SRE_ENGINEER"),
        json={"resolution_summary": "Recovered via fallback provider and verified 200 OK."},
    )
    assert res_inc.status_code == 200
    assert res_inc.json()["status"] == "RESOLVED"


@pytest.mark.asyncio
async def test_6_7_8_9_merchant_onboarding_catalog_normalization_duplicates_and_compliance(
    ops_client: AsyncClient,
    ops_db: AsyncSession,
) -> None:
    # 6. Merchant with invalid GSTIN -> NEEDS_REVIEW (never auto-activated!)
    bad_merch = Merchant(
        code=f"bad-merch-{uuid.uuid4().hex[:6]}",
        name="Unverified Seller",
        legal_name="Unverified Seller Pvt Ltd",
        integration_type="DIRECT_D2C",
        gstin="INVALID_GST",
        support_email="ops@unverified.in",
        status="PENDING",
        is_verified=False,
    )
    ops_db.add(bad_merch)
    await ops_db.commit()

    ob_bad = await ops_client.post(
        f"/api/v1/ops/merchants/{bad_merch.id}/onboard",
        headers=_headers("CATALOG_OPS"),
        json={"feed_format": "CSV", "auto_activate_if_valid": True},
    )
    assert ob_bad.status_code == 201, ob_bad.text
    assert ob_bad.json()["status"] == "NEEDS_REVIEW"
    assert ob_bad.json()["approval_id"] is not None

    # Human approves onboarding -> merchant becomes ACTIVE
    apr = await ops_client.post(
        f"/api/v1/ops/approvals/{ob_bad.json()['approval_id']}/approve",
        headers=_headers("CATALOG_OPS", "compliance-officer"),
        json={"notes": "Manual KYC certificate verified"},
    )
    assert apr.status_code == 200
    ob_hist = (
        await ops_client.get(f"/api/v1/ops/merchants/{bad_merch.id}/onboarding", headers=_headers())
    ).json()
    assert ob_hist[0]["status"] == "ACTIVE"

    # 7, 8, 9. Catalog intelligence: normalization, duplicates, compliance & anomalies
    seeded_merch = (await ops_db.execute(select(Merchant).limit(1))).scalar_one()
    clean_sku = f"OPS-CLEAN-{uuid.uuid4().hex[:6].upper()}"
    prohib_sku = f"OPS-PROHIB-{uuid.uuid4().hex[:6].upper()}"
    anom_sku = f"OPS-ANOM-{uuid.uuid4().hex[:6].upper()}"

    rep_res = await ops_client.post(
        "/api/v1/ops/catalog/analyze",
        headers=_headers("CATALOG_OPS"),
        json={
            "merchant_id": str(seeded_merch.id),
            "source_type": "JSON",
            "ingest_accepted": True,
            "json_records": [
                {
                    "product_slug": f"ops-steel-bottle-{clean_sku.lower()}",
                    "product_name": "  Milton   Insulated Bottle  ",
                    "brand": "milton",
                    "category_slug": "home-kitchen",
                    "sku": clean_sku,
                    "variant_name": "1L Silver",
                    "mrp_inr": "1200",
                    "selling_price_inr": "999",
                    "stock_quantity": "20",
                    "image_url": "https://example.com/ok.jpg",
                    "attributes": '{"capacity":"1L"}',
                },
                {
                    "product_slug": f"ops-steel-bottle-{clean_sku.lower()}",
                    "product_name": "Milton Insulated Bottle",
                    "brand": "milton",
                    "category_slug": "home-kitchen",
                    "sku": clean_sku,
                    "variant_name": "1L Silver",
                    "mrp_inr": "1200",
                    "selling_price_inr": "999",
                    "stock_quantity": "20",
                },
                {
                    "product_slug": "restricted-weapons-pack",
                    "product_name": "Illegal Weapons Kit",
                    "brand": "Unknown",
                    "category_slug": "weapons",
                    "sku": prohib_sku,
                    "variant_name": "Standard",
                    "mrp_inr": "5000",
                    "selling_price_inr": "4500",
                    "stock_quantity": "5",
                },
                {
                    "product_slug": "nike-first-copy-shoe",
                    "product_name": "Nike Master Copy Running Shoe",
                    "brand": "Nike",
                    "category_slug": "footwear",
                    "sku": anom_sku,
                    "variant_name": "UK 9",
                    "mrp_inr": "10000",
                    "selling_price_inr": "1500",
                    "stock_quantity": "15",
                },
            ],
        },
    )
    assert rep_res.status_code == 201, rep_res.text
    rep = rep_res.json()
    assert rep["total_records"] == 4
    assert rep["accepted_products"] == 1
    assert rep["duplicate_products"] == 1
    assert rep["prohibited_flagged"] == 1
    assert rep["counterfeit_flagged"] == 1
    assert rep["review_required_products"] == 2
    assert rep["import_job_id"] is not None

    # Confirm ONLY clean SKU was published; flagged SKUs NEVER ingested!
    ops_db.expire_all()
    clean_v = (
        await ops_db.execute(select(ProductVariant).where(ProductVariant.sku == clean_sku))
    ).scalar_one_or_none()
    prohib_v = (
        await ops_db.execute(select(ProductVariant).where(ProductVariant.sku == prohib_sku))
    ).scalar_one_or_none()
    assert clean_v is not None
    assert prohib_v is None


@pytest.mark.asyncio
async def test_10_11_12_growth_insights_margin_guardrails_and_marketing_consent(
    ops_client: AsyncClient,
    ops_db: AsyncSession,
) -> None:
    # 10. Insights from real DB data
    ins_res = await ops_client.get("/api/v1/ops/growth/insights", headers=_headers("GROWTH_OPS"))
    assert ins_res.status_code == 200, ins_res.text
    assert ins_res.json()["total_orders"] >= 1

    # 11. Margin violation rejected (32% gross - 25% discount = 7% < 15% min margin)
    bad_margin = await ops_client.post(
        "/api/v1/ops/growth/campaigns/recommend",
        headers=_headers("GROWTH_OPS"),
        json={
            "campaign_type": "PERSONALIZED_COUPON",
            "target_cohort": "high_discount_test",
            "budget_cap_inr": "2000.00",
            "discount_pct": "25.00",
            "max_discount_per_order_inr": "500.00",
            "max_discount_per_customer_inr": "1000.00",
            "assumed_gross_margin_pct": "32.00",
        },
    )
    assert bad_margin.status_code == 422
    assert bad_margin.json()["error_code"] == "GROWTH_GUARDRAIL_VIOLATION"

    # Daily budget cap breach rejected (> ₹25,000)
    bad_budget = await ops_client.post(
        "/api/v1/ops/growth/campaigns/recommend",
        headers=_headers("GROWTH_OPS"),
        json={
            "campaign_type": "REORDER_REMINDER",
            "target_cohort": "over_budget_test",
            "budget_cap_inr": "30000.00",
            "discount_pct": "5.00",
            "max_discount_per_order_inr": "200.00",
            "max_discount_per_customer_inr": "400.00",
        },
    )
    assert bad_budget.status_code == 422

    # 12. Valid campaign -> requires human approval -> consent enforced on activation
    users = list((await ops_db.execute(select(User).limit(2))).scalars().all())
    assert len(users) >= 2
    # Grant MARKETING_WHATSAPP to user[0], revoke/absent on user[1]
    existing_c = (
        await ops_db.execute(
            select(UserConsent).where(
                UserConsent.user_id == users[0].id,
                UserConsent.consent_type == "MARKETING_WHATSAPP",
            )
        )
    ).scalar_one_or_none()
    if existing_c is None:
        ops_db.add(
            UserConsent(
                user_id=users[0].id,
                consent_type="MARKETING_WHATSAPP",
                consent_version="v1.0",
                granted=True,
                granted_at=utc_now(),
            )
        )
    else:
        existing_c.granted = True
        existing_c.revoked_at = None

    c2 = (
        await ops_db.execute(
            select(UserConsent).where(
                UserConsent.user_id == users[1].id,
                UserConsent.consent_type == "MARKETING_WHATSAPP",
            )
        )
    ).scalar_one_or_none()
    if c2 is not None:
        c2.granted = False
        c2.revoked_at = utc_now()
    await ops_db.commit()

    rec = await ops_client.post(
        "/api/v1/ops/growth/campaigns/recommend",
        headers=_headers("GROWTH_OPS"),
        json={
            "campaign_type": "REORDER_REMINDER",
            "target_cohort": "repeat_buyers_cohort",
            "budget_cap_inr": "2000.00",
            "discount_pct": "10.00",
            "max_discount_per_order_inr": "300.00",
            "max_discount_per_customer_inr": "600.00",
        },
    )
    assert rec.status_code == 201, rec.text
    camp_id = rec.json()["id"]
    assert rec.json()["status"] == "PENDING_APPROVAL"

    # Cannot activate before approval
    pre_act = await ops_client.post(
        f"/api/v1/ops/growth/campaigns/{camp_id}/activate",
        headers=_headers("GROWTH_OPS"),
    )
    assert pre_act.status_code == 409

    # Approve then activate -> consented user SENT_SIMULATED, unconsented SKIPPED_NO_CONSENT
    app_c = await ops_client.post(
        f"/api/v1/ops/growth/campaigns/{camp_id}/approve",
        headers=_headers("GROWTH_OPS", "growth-lead"),
        json={"notes": "Margin verified"},
    )
    assert app_c.status_code == 200
    assert app_c.json()["status"] == "APPROVED"

    act_c = await ops_client.post(
        f"/api/v1/ops/growth/campaigns/{camp_id}/activate",
        headers=_headers("GROWTH_OPS"),
    )
    assert act_c.status_code == 200, act_c.text
    ev_types = {e["event_type"] for e in act_c.json()["events"]}
    assert "SENT_SIMULATED" in ev_types
    assert "SKIPPED_NO_CONSENT" in ev_types


@pytest.mark.asyncio
async def test_13_14_15_17_finance_reconciliation_risk_findings_and_agent_restrictions(
    ops_client: AsyncClient,
    ops_db: AsyncSession,
) -> None:
    # Seed an unmatched confirmed order & an ignored duplicate webhook for reconciliation detection
    user = (await ops_db.execute(select(User).limit(1))).scalar_one()
    orphan_ord = Order(
        order_number=f"ORD-UNMATCHED-{uuid.uuid4().hex[:6].upper()}",
        user_id=user.id,
        status="CONFIRMED",
        currency="INR",
        subtotal_amount=Decimal("1000.00"),
        discount_amount=Decimal("0.00"),
        gst_amount=Decimal("180.00"),
        delivery_charge=Decimal("0.00"),
        total_amount=Decimal("1180.00"),
    )
    dup_wh = PaymentWebhook(
        provider="DEMO",
        event_id=f"evt_dup_replay_{uuid.uuid4().hex[:8]}",
        event_type="refund.succeeded",
        processing_status="IGNORED",
        signature_verified=True,
        payload={"replayed": True},
    )
    ops_db.add_all([orphan_ord, dup_wh])
    await ops_db.commit()

    # 13 & 14. Run reconciliation batch
    rec_res = await ops_client.post(
        "/api/v1/ops/finance/reconciliation/run",
        headers=_headers("FINANCE_OPS"),
        json={"period_days": 30, "run_fraud_scan": True},
    )
    assert rec_res.status_code == 201, rec_res.text
    batch = rec_res.json()
    assert batch["status"] == "DISCREPANCY_FOUND"
    assert batch["unmatched_records"] >= 2
    assert Decimal(batch["total_discrepancy_inr"]) >= Decimal("1180.00")
    item_statuses = {it["status"] for it in batch["items"]}
    assert "UNMATCHED" in item_statuses
    assert "DUPLICATE" in item_statuses

    # 15. Risk findings labeled RISK_FLAGGED + human review workflow
    rf_list = (
        await ops_client.get("/api/v1/ops/finance/risk-findings", headers=_headers("FINANCE_OPS"))
    ).json()
    assert rf_list["total"] >= 1
    finding = rf_list["findings"][0]
    assert finding["label"] == "RISK_FLAGGED"
    assert finding["review_status"] == "PENDING_REVIEW"

    rev = await ops_client.post(
        f"/api/v1/ops/finance/risk-findings/{finding['id']}/review",
        headers=_headers("FINANCE_OPS", "risk-analyst"),
        json={"review_status": "CLEARED", "review_notes": "Confirmed replay was harmless retry."},
    )
    assert rev.status_code == 200
    assert rev.json()["review_status"] == "CLEARED"

    # 17. Agent tool restrictions (ops MCP tools are read-only) & LangGraph loop prevention
    ops_tools = [t for name, t in MCP_TOOL_REGISTRY.items() if name.startswith("ops_")]
    assert len(ops_tools) == 8
    assert all(not t.mutating for t in ops_tools)

    out, _ = await invoke_mcp_tool(ops_db, "ops_finance_list_risk_findings", {"limit": 5})
    assert out["total"] >= 1

    fw = AutonomousOpsFramework()
    graph = AutonomousOpsLangGraph(
        framework=fw,
        sre_service=SreDevOpsAgentService(fw),
        catalog_service=CatalogMerchantOnboardingAgentService(
            fw, CatalogIngestionService(embedding_provider=EmbeddingProvider(Settings()))
        ),
        growth_service=GrowthMarginAgentService(fw),
        finance_service=FinanceFraudSentinelService(fw),
    )
    # Normal single-hop works
    ok_state = await graph.invoke_agent(
        ops_db, target_agent="growth_margin_agent", actor_id="test", hop_count=0
    )
    assert ok_state.get("blocked_reason") is None
    assert "Growth insights computed" in ok_state.get("summary", "")

    # Loop prevention blocks hop_count >= 1
    loop_state = await graph.invoke_agent(
        ops_db, target_agent="growth_margin_agent", actor_id="test", hop_count=1
    )
    assert "Loop prevention" in (loop_state.get("blocked_reason") or "")
