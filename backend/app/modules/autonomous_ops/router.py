from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select

from app.core.errors import AppError
from app.db.session import DbSession
from app.domains.autonomous_ops.models import (
    FinanceReconciliationBatch,
    FraudRiskFinding,
    GrowthCampaign,
    OperationsApproval,
    OperationsIncident,
)
from app.domains.autonomous_ops.schemas import (
    CampaignDecisionRequest,
    CampaignRecommendRequest,
    CatalogAnalyzeRequest,
    CatalogQualityReportRead,
    CatalogReportListResponse,
    FraudRiskFindingListResponse,
    FraudRiskFindingRead,
    GlobalKillSwitchRequest,
    GrowthCampaignListResponse,
    GrowthCampaignRead,
    GrowthInsightsResponse,
    IncidentAcknowledgeRequest,
    IncidentListResponse,
    IncidentRead,
    IncidentRemediateRequest,
    IncidentResolveRequest,
    MerchantOnboardingJobRead,
    MerchantOnboardRequest,
    OpsAgentPauseRequest,
    OpsAgentRead,
    OpsAgentRunRequest,
    OpsApprovalDecisionRequest,
    OpsApprovalListResponse,
    OpsApprovalRead,
    OpsControlRead,
    OpsExecutionRead,
    OpsOverviewResponse,
    ReconciliationBatchListResponse,
    ReconciliationBatchRead,
    ReconciliationRunRequest,
    RemediationActionRead,
    RiskFindingReviewRequest,
    SimulateFailureRequest,
)
from app.modules.autonomous_ops.auth import OpsActor, require_ops_roles, verify_ops_actor
from app.modules.autonomous_ops.catalog_agent import CatalogMerchantOnboardingAgentService
from app.modules.autonomous_ops.finance_agent import FinanceFraudSentinelService
from app.modules.autonomous_ops.framework import AutonomousOpsFramework
from app.modules.autonomous_ops.growth_agent import GrowthMarginAgentService
from app.modules.autonomous_ops.metrics import get_runtime_metrics
from app.modules.autonomous_ops.sre_agent import SreDevOpsAgentService
from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
from app.modules.hybrid_catalog_search.ingestion import CatalogIngestionService

ops_core_router = APIRouter(prefix="/ops", tags=["3. Multi-Agent Orchestrator"])
ops_catalog_router = APIRouter(prefix="/ops", tags=["5. Hybrid Catalog & Search Engine"])
ops_growth_router = APIRouter(prefix="/ops", tags=["7. Deterministic Guardrail & Cart Ledger"])
ops_finance_router = APIRouter(prefix="/ops", tags=["8. Payment & Settlement Engine"])

ViewerActor = Annotated[OpsActor, Depends(verify_ops_actor)]
AdminOrSreActor = Annotated[OpsActor, Depends(require_ops_roles("SRE_ENGINEER"))]
CatalogOpsActor = Annotated[OpsActor, Depends(require_ops_roles("CATALOG_OPS"))]
GrowthOpsActor = Annotated[OpsActor, Depends(require_ops_roles("GROWTH_OPS"))]
FinanceOpsActor = Annotated[OpsActor, Depends(require_ops_roles("FINANCE_OPS"))]
ApproverActor = Annotated[
    OpsActor,
    Depends(require_ops_roles("SRE_ENGINEER", "CATALOG_OPS", "GROWTH_OPS", "FINANCE_OPS")),
]


def _get_services(
    request: Request,
) -> tuple[
    AutonomousOpsFramework,
    SreDevOpsAgentService,
    CatalogMerchantOnboardingAgentService,
    GrowthMarginAgentService,
    FinanceFraudSentinelService,
]:
    fw = getattr(request.app.state, "ops_framework", None)
    if fw is None:
        fw = AutonomousOpsFramework()
        request.app.state.ops_framework = fw
    sre = getattr(request.app.state, "sre_agent_service", None)
    if sre is None:
        sre = SreDevOpsAgentService(fw)
        request.app.state.sre_agent_service = sre
    cat = getattr(request.app.state, "catalog_ops_service", None)
    if cat is None:
        ing = getattr(request.app.state, "catalog_ingestion_service", None)
        if ing is None:
            ing = CatalogIngestionService(
                embedding_provider=EmbeddingProvider(request.app.state.settings)
            )
        cat = CatalogMerchantOnboardingAgentService(fw, ing)
        request.app.state.catalog_ops_service = cat
    growth = getattr(request.app.state, "growth_ops_service", None)
    if growth is None:
        growth = GrowthMarginAgentService(fw)
        request.app.state.growth_ops_service = growth
    fin = getattr(request.app.state, "finance_ops_service", None)
    if fin is None:
        fin = FinanceFraudSentinelService(fw)
        request.app.state.finance_ops_service = fin
    return fw, sre, cat, growth, fin


# ----------------------------------------------------------------------
# Overview, Kill Switches & SRE
# ----------------------------------------------------------------------


@ops_core_router.get(
    "/overview",
    response_model=OpsOverviewResponse,
    summary="Autonomous operations governance overview, agent health, and runtime metrics",
)
async def get_ops_overview(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> OpsOverviewResponse:
    fw, _, _, _, _ = _get_services(request)
    ctrl = await fw.get_or_create_control(session)
    agents = await fw.list_agents(session)
    await session.commit()

    open_inc = int(
        (
            await session.execute(
                select(func.count(OperationsIncident.id)).where(
                    OperationsIncident.status != "RESOLVED"
                )
            )
        ).scalar_one()
        or 0
    )
    p1_p2 = int(
        (
            await session.execute(
                select(func.count(OperationsIncident.id)).where(
                    OperationsIncident.status != "RESOLVED",
                    OperationsIncident.severity.in_(("P1", "P2")),
                )
            )
        ).scalar_one()
        or 0
    )
    pending_appr = int(
        (
            await session.execute(
                select(func.count(OperationsApproval.id)).where(
                    OperationsApproval.status == "PENDING"
                )
            )
        ).scalar_one()
        or 0
    )
    pending_risk = int(
        (
            await session.execute(
                select(func.count(FraudRiskFinding.id)).where(
                    FraudRiskFinding.review_status == "PENDING_REVIEW"
                )
            )
        ).scalar_one()
        or 0
    )
    active_camps = int(
        (
            await session.execute(
                select(func.count(GrowthCampaign.id)).where(GrowthCampaign.status == "ACTIVE")
            )
        ).scalar_one()
        or 0
    )
    latest_rec = (
        await session.execute(
            select(FinanceReconciliationBatch.status)
            .order_by(FinanceReconciliationBatch.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return OpsOverviewResponse(
        control=fw.to_control_read(ctrl),
        agents=agents,
        open_incidents=open_inc,
        p1_p2_incidents=p1_p2,
        pending_approvals=pending_appr,
        pending_risk_findings=pending_risk,
        active_campaigns=active_camps,
        latest_reconciliation_status=latest_rec,
        runtime_metrics=get_runtime_metrics().snapshot(),
    )


@ops_core_router.post(
    "/kill-switch",
    response_model=OpsControlRead,
    summary="Enable or disable the global autonomous operations kill switch",
)
async def toggle_global_kill_switch(
    payload: GlobalKillSwitchRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> OpsControlRead:
    fw, _, _, _, _ = _get_services(request)
    return await fw.set_global_kill_switch(
        session,
        enabled=payload.enabled,
        reason=payload.reason,
        actor_id=actor.actor_id,
    )


@ops_core_router.post(
    "/sre/simulate-failure",
    status_code=status.HTTP_201_CREATED,
    summary="Inject a clearly labelled local failure to test SRE incident detection",
)
async def simulate_sre_failure(
    payload: SimulateFailureRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> dict:
    _, sre, _, _, _ = _get_services(request)
    redis_mgr = getattr(request.app.state, "redis", None)
    return await sre.simulate_failure(
        session, payload, actor_id=actor.actor_id, redis_manager=redis_mgr
    )


@ops_core_router.get(
    "/incidents",
    response_model=IncidentListResponse,
    summary="List SRE operational incidents filtered by status or severity",
)
async def list_incidents(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    severity: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> IncidentListResponse:
    _, sre, _, _, _ = _get_services(request)
    return await sre.list_incidents(session, status=status_filter, severity=severity, limit=limit)


@ops_core_router.get(
    "/incidents/{incident_id}",
    response_model=IncidentRead,
    summary="Get SRE incident details, metrics snapshot, timeline, and remediations",
)
async def get_incident(
    incident_id: uuid.UUID,
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> IncidentRead:
    _, sre, _, _, _ = _get_services(request)
    return await sre.get_incident(session, incident_id)


@ops_core_router.post(
    "/incidents/{incident_id}/acknowledge",
    response_model=IncidentRead,
    summary="Acknowledge an open SRE incident",
)
async def acknowledge_incident(
    incident_id: uuid.UUID,
    payload: IncidentAcknowledgeRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> IncidentRead:
    _, sre, _, _, _ = _get_services(request)
    return await sre.acknowledge_incident(
        session, incident_id, actor_id=actor.actor_id, notes=payload.notes
    )


@ops_core_router.post(
    "/incidents/{incident_id}/resolve",
    response_model=IncidentRead,
    summary="Resolve an SRE incident with root-cause resolution notes",
)
async def resolve_incident(
    incident_id: uuid.UUID,
    payload: IncidentResolveRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> IncidentRead:
    _, sre, _, _, _ = _get_services(request)
    return await sre.resolve_incident(
        session,
        incident_id,
        actor_id=actor.actor_id,
        resolution_summary=payload.resolution_summary,
    )


@ops_core_router.post(
    "/incidents/{incident_id}/remediate",
    response_model=RemediationActionRead,
    summary="Execute a safe remediation or queue a high-impact remediation for human approval",
)
async def remediate_incident(
    incident_id: uuid.UUID,
    payload: IncidentRemediateRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> RemediationActionRead:
    _, sre, _, _, _ = _get_services(request)
    return await sre.remediate_incident(session, incident_id, payload, actor_id=actor.actor_id)


# ----------------------------------------------------------------------
# Agent Registry & Execution Lifecycle
# ----------------------------------------------------------------------


@ops_core_router.get(
    "/agents",
    response_model=list[OpsAgentRead],
    summary="List registered autonomous operations agents and their status",
)
async def list_ops_agents(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> list[OpsAgentRead]:
    fw, _, _, _, _ = _get_services(request)
    agents = await fw.list_agents(session)
    await session.commit()
    return agents


@ops_core_router.get(
    "/agents/{agent_id}/executions",
    response_model=list[OpsExecutionRead],
    summary="List execution history and tool calls for an autonomous operations agent",
)
async def list_ops_agent_executions(
    agent_id: str,
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[OpsExecutionRead]:
    fw, _, _, _, _ = _get_services(request)
    return await fw.list_agent_executions(session, agent_id, limit=limit)


@ops_core_router.post(
    "/agents/{agent_id}/run",
    response_model=OpsExecutionRead,
    summary="Trigger a scheduled, event-driven, or manual idempotent operations agent run",
)
async def run_ops_agent(
    agent_id: str,
    payload: OpsAgentRunRequest,
    session: DbSession,
    request: Request,
    actor: ApproverActor,
) -> OpsExecutionRead:
    fw, sre, cat, growth, fin = _get_services(request)
    agent = await fw.get_agent_by_identifier(session, agent_id)
    redis_mgr = getattr(request.app.state, "redis", None)

    if agent.name == "sre_devops_agent":
        runner = lambda: sre.inspect_and_detect(  # noqa: E731
            session, actor_id=actor.actor_id, redis_manager=redis_mgr
        )
    elif agent.name == "catalog_merchant_onboarding_agent":
        runner = lambda: cat.run_scheduled_audit(session, actor_id=actor.actor_id)  # noqa: E731
    elif agent.name == "growth_margin_agent":
        runner = lambda: growth.run_scheduled_growth_analysis(  # noqa: E731
            session, actor_id=actor.actor_id
        )
    elif agent.name == "finance_fraud_sentinel":
        runner = lambda: fin.run_scheduled_finance_sweep(  # noqa: E731
            session, actor_id=actor.actor_id
        )
    else:
        raise AppError(f"Unsupported agent '{agent.name}'.", status_code=400)

    return await fw.execute_ops_agent(
        session,
        agent_name=agent.name,
        trigger_type=payload.trigger_type,
        trigger_reference=payload.trigger_reference,
        idempotency_key=payload.idempotency_key,
        actor_id=actor.actor_id,
        request_summary=f"{payload.trigger_type} run for {agent.name}",
        runner=runner,
    )


@ops_core_router.post(
    "/agents/{agent_id}/pause",
    response_model=OpsAgentRead,
    summary="Pause an individual autonomous operations agent (per-agent kill switch)",
)
async def pause_ops_agent(
    agent_id: str,
    payload: OpsAgentPauseRequest,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> OpsAgentRead:
    fw, _, _, _, _ = _get_services(request)
    return await fw.pause_agent(session, agent_id, reason=payload.reason, actor_id=actor.actor_id)


@ops_core_router.post(
    "/agents/{agent_id}/resume",
    response_model=OpsAgentRead,
    summary="Resume a paused autonomous operations agent",
)
async def resume_ops_agent(
    agent_id: str,
    session: DbSession,
    request: Request,
    actor: AdminOrSreActor,
) -> OpsAgentRead:
    fw, _, _, _, _ = _get_services(request)
    return await fw.resume_agent(session, agent_id, actor_id=actor.actor_id)


# ----------------------------------------------------------------------
# Catalog & Merchant Onboarding
# ----------------------------------------------------------------------


@ops_catalog_router.post(
    "/merchants/{merchant_id}/onboard",
    response_model=MerchantOnboardingJobRead,
    status_code=status.HTTP_201_CREATED,
    summary="Validate merchant metadata/GSTIN/feed and advance onboarding state machine",
)
async def onboard_merchant(
    merchant_id: uuid.UUID,
    payload: MerchantOnboardRequest,
    session: DbSession,
    request: Request,
    actor: CatalogOpsActor,
) -> MerchantOnboardingJobRead:
    _, _, cat, _, _ = _get_services(request)
    return await cat.onboard_merchant(session, merchant_id, payload, actor_id=actor.actor_id)


@ops_catalog_router.get(
    "/merchants/{merchant_id}/onboarding",
    response_model=list[MerchantOnboardingJobRead],
    summary="Retrieve onboarding job history and validation checks for a merchant",
)
async def get_merchant_onboarding(
    merchant_id: uuid.UUID,
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> list[MerchantOnboardingJobRead]:
    _, _, cat, _, _ = _get_services(request)
    return await cat.get_merchant_onboarding(session, merchant_id)


@ops_catalog_router.post(
    "/catalog/analyze",
    response_model=CatalogQualityReportRead,
    status_code=status.HTTP_201_CREATED,
    summary="Analyze, normalize, compliance-check, and selectively ingest a CSV/JSON catalog feed",
)
async def analyze_catalog(
    payload: CatalogAnalyzeRequest,
    session: DbSession,
    request: Request,
    actor: CatalogOpsActor,
) -> CatalogQualityReportRead:
    _, _, cat, _, _ = _get_services(request)
    return await cat.analyze_and_onboard_catalog(session, payload, actor_id=actor.actor_id)


@ops_catalog_router.get(
    "/catalog/reports",
    response_model=CatalogReportListResponse,
    summary="List catalog onboarding quality & compliance reports",
)
async def list_catalog_reports(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    merchant_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> CatalogReportListResponse:
    _, _, cat, _, _ = _get_services(request)
    return await cat.list_reports(session, merchant_id=merchant_id, limit=limit)


# ----------------------------------------------------------------------
# Growth & Margin Optimization
# ----------------------------------------------------------------------


@ops_growth_router.get(
    "/growth/insights",
    response_model=GrowthInsightsResponse,
    summary="Compute live cart abandonment, conversion, cohort, and merchant growth insights",
)
async def get_growth_insights(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> GrowthInsightsResponse:
    _, _, _, growth, _ = _get_services(request)
    return await growth.compute_growth_insights(session)


@ops_growth_router.post(
    "/growth/campaigns/recommend",
    response_model=GrowthCampaignRead,
    status_code=status.HTTP_201_CREATED,
    summary="Recommend a margin-guarded growth campaign awaiting human approval",
)
async def recommend_growth_campaign(
    payload: CampaignRecommendRequest,
    session: DbSession,
    request: Request,
    actor: GrowthOpsActor,
) -> GrowthCampaignRead:
    _, _, _, growth, _ = _get_services(request)
    return await growth.recommend_campaign(session, payload, actor_id=actor.actor_id)


@ops_growth_router.get(
    "/growth/campaigns",
    response_model=GrowthCampaignListResponse,
    summary="List growth campaigns and their approval/consent delivery events",
)
async def list_growth_campaigns(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> GrowthCampaignListResponse:
    _, _, _, growth, _ = _get_services(request)
    return await growth.list_campaigns(session, status=status_filter, limit=limit)


@ops_growth_router.post(
    "/growth/campaigns/{campaign_id}/approve",
    response_model=GrowthCampaignRead,
    summary="Human approval required before activating a growth campaign",
)
async def approve_growth_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignDecisionRequest,
    session: DbSession,
    request: Request,
    actor: GrowthOpsActor,
) -> GrowthCampaignRead:
    _, _, _, growth, _ = _get_services(request)
    return await growth.approve_campaign(
        session, campaign_id, actor_id=actor.actor_id, notes=payload.notes
    )


@ops_growth_router.post(
    "/growth/campaigns/{campaign_id}/activate",
    response_model=GrowthCampaignRead,
    summary="Activate an approved campaign with strict DPDP marketing consent enforcement",
)
async def activate_growth_campaign(
    campaign_id: uuid.UUID,
    session: DbSession,
    request: Request,
    actor: GrowthOpsActor,
) -> GrowthCampaignRead:
    _, _, _, growth, _ = _get_services(request)
    return await growth.activate_campaign(session, campaign_id, actor_id=actor.actor_id)


# ----------------------------------------------------------------------
# Finance & Fraud Sentinel
# ----------------------------------------------------------------------


@ops_finance_router.post(
    "/finance/reconciliation/run",
    response_model=ReconciliationBatchRead,
    status_code=status.HTTP_201_CREATED,
    summary="Run a deterministic financial reconciliation batch and optional risk scan",
)
async def run_finance_reconciliation(
    payload: ReconciliationRunRequest,
    session: DbSession,
    request: Request,
    actor: FinanceOpsActor,
) -> ReconciliationBatchRead:
    _, _, _, _, fin = _get_services(request)
    return await fin.run_reconciliation(session, payload, actor_id=actor.actor_id)


@ops_finance_router.get(
    "/finance/reconciliation",
    response_model=ReconciliationBatchListResponse,
    summary="List financial reconciliation batches",
)
async def list_finance_reconciliations(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> ReconciliationBatchListResponse:
    _, _, _, _, fin = _get_services(request)
    return await fin.list_batches(session, limit=limit)


@ops_finance_router.get(
    "/finance/reconciliation/{batch_id}",
    response_model=ReconciliationBatchRead,
    summary="Retrieve a financial reconciliation batch with per-record discrepancy items",
)
async def get_finance_reconciliation(
    batch_id: uuid.UUID,
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
) -> ReconciliationBatchRead:
    _, _, _, _, fin = _get_services(request)
    return await fin.get_batch(session, batch_id)


@ops_finance_router.get(
    "/finance/risk-findings",
    response_model=FraudRiskFindingListResponse,
    summary="List explainable RISK_FLAGGED financial anomaly findings",
)
async def list_risk_findings(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    review_status: Annotated[str | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> FraudRiskFindingListResponse:
    _, _, _, _, fin = _get_services(request)
    return await fin.list_risk_findings(
        session, review_status=review_status, severity=severity, limit=limit
    )


@ops_finance_router.post(
    "/finance/risk-findings/{finding_id}/review",
    response_model=FraudRiskFindingRead,
    summary="Record human investigation outcome for a RISK_FLAGGED finding",
)
async def review_risk_finding(
    finding_id: uuid.UUID,
    payload: RiskFindingReviewRequest,
    session: DbSession,
    request: Request,
    actor: FinanceOpsActor,
) -> FraudRiskFindingRead:
    _, _, _, _, fin = _get_services(request)
    return await fin.review_risk_finding(session, finding_id, payload, actor_id=actor.actor_id)


# ----------------------------------------------------------------------
# Unified Human Approvals
# ----------------------------------------------------------------------


@ops_core_router.get(
    "/approvals",
    response_model=OpsApprovalListResponse,
    summary="List human-in-the-loop governance approvals across all operations agents",
)
async def list_ops_approvals(
    session: DbSession,
    request: Request,
    _actor: ViewerActor,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    agent_name: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> OpsApprovalListResponse:
    fw, _, _, _, _ = _get_services(request)
    items = await fw.list_approvals(
        session, status=status_filter, agent_name=agent_name, limit=limit
    )
    return OpsApprovalListResponse(total=len(items), approvals=items)


@ops_core_router.post(
    "/approvals/{approval_id}/approve",
    response_model=OpsApprovalRead,
    summary="Approve a pending high-impact operations request",
)
async def approve_ops_approval(
    approval_id: uuid.UUID,
    payload: OpsApprovalDecisionRequest,
    session: DbSession,
    request: Request,
    actor: ApproverActor,
) -> OpsApprovalRead:
    fw, _, _, _, _ = _get_services(request)
    return await fw.decide_approval(
        session, approval_id, approved=True, decided_by=actor.actor_id, notes=payload.notes
    )


@ops_core_router.post(
    "/approvals/{approval_id}/reject",
    response_model=OpsApprovalRead,
    summary="Reject a pending high-impact operations request",
)
async def reject_ops_approval(
    approval_id: uuid.UUID,
    payload: OpsApprovalDecisionRequest,
    session: DbSession,
    request: Request,
    actor: ApproverActor,
) -> OpsApprovalRead:
    fw, _, _, _, _ = _get_services(request)
    return await fw.decide_approval(
        session, approval_id, approved=False, decided_by=actor.actor_id, notes=payload.notes
    )
