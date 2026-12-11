from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.agents.models import (
    AgentDefinition,
    AgentExecution,
    AgentExecutionStep,
    AgentToolCall,
)
from app.domains.autonomous_ops.models import (
    GrowthCampaign,
    MerchantOnboardingJob,
    OperationsApproval,
    OperationsControl,
    OperationsIncident,
    OperationsRemediationAction,
)
from app.domains.autonomous_ops.schemas import (
    OpsAgentRead,
    OpsApprovalRead,
    OpsControlRead,
    OpsExecutionRead,
    OpsToolCallRead,
)
from app.domains.merchants.models import Merchant
from app.domains.operations.models import AuditLog, SystemEvent

OPS_AGENT_SPECS: list[dict[str, Any]] = [
    {
        "name": "sre_devops_agent",
        "display_name": "Self-Healing SRE & DevOps Agent",
        "description": (
            "Monitors API latency, 5xx spikes, PostgreSQL/Redis health, webhook and job failures, "
            "classifies P1-P4 incidents, and runs safe bounded remediations with kill switches."
        ),
        "schedule": "*/5 * * * *",
        "allowed_tools": [
            "sre_inspect_health",
            "sre_list_incidents",
            "sre_propose_remediation",
        ],
    },
    {
        "name": "catalog_merchant_onboarding_agent",
        "display_name": "AI Catalog & Merchant Onboarding Agent",
        "description": (
            "Validates merchant onboarding KYC/feed configuration, normalizes CSV/JSON catalogs, "
            "detects duplicates, price anomalies (>30%), counterfeit & prohibited items."
        ),
        "schedule": "*/15 * * * *",
        "allowed_tools": [
            "ops_validate_merchant_onboarding",
            "ops_analyze_catalog_feed",
        ],
    },
    {
        "name": "growth_margin_agent",
        "display_name": "Growth & Margin Optimization Agent",
        "description": (
            "Computes funnel, abandonment, retention, and merchant insights from live PostgreSQL "
            "data and recommends margin-guarded, consent-gated campaigns."
        ),
        "schedule": "0 */6 * * *",
        "allowed_tools": [
            "ops_compute_growth_insights",
            "ops_recommend_growth_campaign",
        ],
    },
    {
        "name": "finance_fraud_sentinel",
        "display_name": "Finance & Fraud Sentinel",
        "description": (
            "Reconciles orders, captured payments, refunds, settlements, and webhooks; flags "
            "explainable deterministic RISK_FLAGGED anomalies for human investigation."
        ),
        "schedule": "0 * * * *",
        "allowed_tools": [
            "ops_run_finance_reconciliation",
            "ops_list_risk_findings",
        ],
    },
]

OPS_AGENT_NAMES = {spec["name"] for spec in OPS_AGENT_SPECS}
DEFAULT_CONTROL_KEY = "global"


class TransientOpsError(Exception):
    """Retryable transient operational error (network blip, lock timeout, temporary 503)."""


@dataclass
class OpsAgentRunResult:
    summary: str
    actions_proposed: list[dict[str, Any]] = field(default_factory=list)
    actions_executed: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    estimated_financial_impact_inr: Decimal | None = None
    requires_human_approval: bool = False
    simulated: bool = True
    output_payload: dict[str, Any] = field(default_factory=dict)


class AutonomousOpsFramework:
    """Shared registry, kill-switch control plane, idempotent runner, and approval engine."""

    async def write_audit(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                before_state=before_state,
                after_state=after_state,
                metadata_json=metadata or {},
            )
        )

    async def get_or_create_control(self, session: AsyncSession) -> OperationsControl:
        ctrl = (
            await session.execute(
                select(OperationsControl).where(
                    OperationsControl.control_key == DEFAULT_CONTROL_KEY
                )
            )
        ).scalar_one_or_none()
        if ctrl is None:
            ctrl = OperationsControl(
                control_key=DEFAULT_CONTROL_KEY,
                global_kill_switch=False,
                disabled_integrations_json=[],
                fallback_overrides_json={},
            )
            session.add(ctrl)
            await session.flush()
        return ctrl

    async def ensure_agents_registered(self, session: AsyncSession) -> list[AgentDefinition]:
        """Idempotently register all 4 autonomous operations agents in agent_definitions."""
        existing_rows = list(
            (
                await session.execute(
                    select(AgentDefinition).where(AgentDefinition.name.in_(OPS_AGENT_NAMES))
                )
            )
            .scalars()
            .all()
        )
        by_name = {a.name: a for a in existing_rows}
        created = False
        for spec in OPS_AGENT_SPECS:
            if spec["name"] not in by_name:
                agent = AgentDefinition(
                    name=spec["name"],
                    display_name=spec["display_name"],
                    description=spec["description"],
                    agent_type="OPERATIONS",
                    default_llm_model="deterministic_ops_engine",
                    config_json={
                        "schedule": spec["schedule"],
                        "allowed_tools": spec["allowed_tools"],
                        "max_agent_nesting_depth": 1,
                    },
                    is_active=True,
                    is_paused=False,
                )
                session.add(agent)
                by_name[spec["name"]] = agent
                created = True
        if created:
            await session.flush()
        return [by_name[s["name"]] for s in OPS_AGENT_SPECS]

    async def get_agent_by_identifier(
        self, session: AsyncSession, agent_id_or_name: str
    ) -> AgentDefinition:
        await self.ensure_agents_registered(session)
        agent: AgentDefinition | None = None
        try:
            parsed_uuid = uuid.UUID(agent_id_or_name)
            agent = (
                await session.execute(
                    select(AgentDefinition).where(AgentDefinition.id == parsed_uuid)
                )
            ).scalar_one_or_none()
        except ValueError:
            agent = (
                await session.execute(
                    select(AgentDefinition).where(AgentDefinition.name == agent_id_or_name)
                )
            ).scalar_one_or_none()

        if agent is None or agent.agent_type != "OPERATIONS":
            raise AppError(
                f"Operations agent '{agent_id_or_name}' not found.",
                error_code="OPS_AGENT_NOT_FOUND",
                status_code=404,
            )
        return agent

    async def list_agents(self, session: AsyncSession) -> list[OpsAgentRead]:
        agents = await self.ensure_agents_registered(session)
        out: list[OpsAgentRead] = []
        for agent in agents:
            count = int(
                (
                    await session.execute(
                        select(func.count(AgentExecution.id)).where(
                            AgentExecution.agent_definition_id == agent.id
                        )
                    )
                ).scalar_one()
                or 0
            )
            latest = (
                await session.execute(
                    select(AgentExecution)
                    .where(AgentExecution.agent_definition_id == agent.id)
                    .order_by(AgentExecution.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            out.append(
                OpsAgentRead(
                    id=agent.id,
                    name=agent.name,
                    display_name=agent.display_name,
                    description=agent.description,
                    agent_type=agent.agent_type,
                    is_active=agent.is_active,
                    is_paused=agent.is_paused,
                    paused_reason=agent.paused_reason,
                    config_json=agent.config_json or {},
                    recent_execution_count=count,
                    last_execution_status=latest.status if latest else None,
                    last_execution_at=latest.started_at if latest else None,
                )
            )
        return out

    async def set_global_kill_switch(
        self,
        session: AsyncSession,
        *,
        enabled: bool,
        reason: str,
        actor_id: str,
    ) -> OpsControlRead:
        ctrl = await self.get_or_create_control(session)
        before = ctrl.global_kill_switch
        ctrl.global_kill_switch = enabled
        ctrl.kill_switch_reason = reason
        ctrl.kill_switch_updated_by = actor_id
        await self.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="GLOBAL_KILL_SWITCH_ENABLED" if enabled else "GLOBAL_KILL_SWITCH_DISABLED",
            resource_type="OPERATIONS_CONTROL",
            resource_id=str(ctrl.id),
            before_state={"global_kill_switch": before},
            after_state={"global_kill_switch": enabled, "reason": reason},
        )
        await session.commit()
        await session.refresh(ctrl)
        return self.to_control_read(ctrl)

    def to_control_read(self, ctrl: OperationsControl) -> OpsControlRead:
        return OpsControlRead(
            global_kill_switch=ctrl.global_kill_switch,
            kill_switch_reason=ctrl.kill_switch_reason,
            kill_switch_updated_by=ctrl.kill_switch_updated_by,
            disabled_integrations=list(ctrl.disabled_integrations_json or []),
            fallback_overrides=dict(ctrl.fallback_overrides_json or {}),
            updated_at=ctrl.updated_at,
        )

    async def pause_agent(
        self,
        session: AsyncSession,
        agent_id_or_name: str,
        *,
        reason: str,
        actor_id: str,
    ) -> OpsAgentRead:
        agent = await self.get_agent_by_identifier(session, agent_id_or_name)
        agent.is_paused = True
        agent.paused_reason = reason
        await self.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="OPS_AGENT_PAUSED",
            resource_type="AGENT_DEFINITION",
            resource_id=str(agent.id),
            after_state={"name": agent.name, "is_paused": True, "reason": reason},
        )
        await session.commit()
        agents = await self.list_agents(session)
        return next(a for a in agents if a.id == agent.id)

    async def resume_agent(
        self,
        session: AsyncSession,
        agent_id_or_name: str,
        *,
        actor_id: str,
    ) -> OpsAgentRead:
        agent = await self.get_agent_by_identifier(session, agent_id_or_name)
        agent.is_paused = False
        agent.paused_reason = None
        await self.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="OPS_AGENT_RESUMED",
            resource_type="AGENT_DEFINITION",
            resource_id=str(agent.id),
            after_state={"name": agent.name, "is_paused": False},
        )
        await session.commit()
        agents = await self.list_agents(session)
        return next(a for a in agents if a.id == agent.id)

    def to_execution_read(
        self, execution: AgentExecution, *, replayed: bool = False
    ) -> OpsExecutionRead:
        return OpsExecutionRead(
            id=execution.id,
            agent_definition_id=execution.agent_definition_id,
            agent_name=execution.agent_name,
            status=execution.status,
            trigger_type=execution.trigger_type,
            trigger_reference=execution.trigger_reference,
            idempotency_key=execution.idempotency_key,
            user_request=execution.user_request,
            duration_ms=execution.duration_ms,
            retry_count=execution.retry_count,
            failure_class=execution.failure_class,
            dead_lettered=execution.dead_lettered,
            actions_proposed_json=list(execution.actions_proposed_json or []),
            actions_executed_json=list(execution.actions_executed_json or []),
            estimated_financial_impact_inr=execution.estimated_financial_impact_inr,
            requires_human_approval=execution.requires_human_approval,
            simulated=execution.simulated,
            error_message=execution.error_message,
            idempotency_replayed=replayed,
            started_at=execution.started_at,
            completed_at=execution.completed_at,
            tool_calls=[
                OpsToolCallRead(
                    id=tc.id,
                    tool_name=tc.tool_name,
                    status=tc.status,
                    duration_ms=tc.duration_ms,
                    request_payload=tc.request_payload or {},
                    response_payload=tc.response_payload or {},
                    error_message=tc.error_message,
                    called_at=tc.called_at,
                )
                for tc in (execution.tool_calls or [])
            ],
        )

    async def list_agent_executions(
        self,
        session: AsyncSession,
        agent_id_or_name: str,
        *,
        limit: int = 30,
    ) -> list[OpsExecutionRead]:
        agent = await self.get_agent_by_identifier(session, agent_id_or_name)
        rows = list(
            (
                await session.execute(
                    select(AgentExecution)
                    .where(AgentExecution.agent_definition_id == agent.id)
                    .options(selectinload(AgentExecution.tool_calls))
                    .order_by(AgentExecution.started_at.desc())
                    .limit(min(max(limit, 1), 100))
                )
            )
            .scalars()
            .all()
        )
        return [self.to_execution_read(r) for r in rows]

    async def execute_ops_agent(
        self,
        session: AsyncSession,
        *,
        agent_name: str,
        trigger_type: str,
        trigger_reference: str | None,
        idempotency_key: str | None,
        actor_id: str,
        request_summary: str,
        runner: Callable[[], Awaitable[OpsAgentRunResult]],
        max_retries: int | None = None,
        timeout_seconds: float | None = None,
    ) -> OpsExecutionRead:
        """Execute an operations agent with kill-switch, idempotency, retries, timeout & DLQ."""
        agent = await self.get_agent_by_identifier(session, agent_name)
        ctrl = await self.get_or_create_control(session)

        # 1. Idempotency check for scheduled / event-triggered runs
        if idempotency_key:
            existing = (
                await session.execute(
                    select(AgentExecution)
                    .where(AgentExecution.idempotency_key == idempotency_key)
                    .options(selectinload(AgentExecution.tool_calls))
                )
            ).scalar_one_or_none()
            if existing is not None:
                return self.to_execution_read(existing, replayed=True)

        # 2. Enforce global and per-agent kill switches
        if ctrl.global_kill_switch:
            raise AppError(
                f"Global autonomous operations kill switch is active: "
                f"{ctrl.kill_switch_reason or 'paused by operator'}.",
                error_code="GLOBAL_KILL_SWITCH_ACTIVE",
                status_code=423,
            )
        if agent.is_paused or not agent.is_active:
            raise AppError(
                f"Operations agent '{agent.name}' is currently paused: "
                f"{agent.paused_reason or 'paused by operator'}.",
                error_code="AGENT_PAUSED",
                status_code=423,
            )

        settings = get_settings()
        retries = settings.ops_max_retries if max_retries is None else max_retries
        timeout = (
            settings.ops_execution_timeout_seconds if timeout_seconds is None else timeout_seconds
        )

        started_at = utc_now()
        started_perf = time.perf_counter()

        execution = AgentExecution(
            agent_definition_id=agent.id,
            agent_name=agent.name,
            user_request=request_summary,
            status="RUNNING",
            selected_llm="deterministic_ops_engine",
            trigger_type=trigger_type,
            trigger_reference=trigger_reference,
            idempotency_key=idempotency_key,
            started_at=started_at,
            simulated=True,
        )
        session.add(execution)
        await session.flush()

        attempt = 0
        last_error: str | None = None
        failure_class: str | None = None
        run_result: OpsAgentRunResult | None = None

        while attempt <= retries:
            try:
                run_result = await asyncio.wait_for(runner(), timeout=timeout)
                break
            except TimeoutError:
                failure_class = "TIMEOUT"
                last_error = f"Execution exceeded timeout of {timeout}s."
                execution.status = "TIMED_OUT"
                break
            except TransientOpsError as exc:
                failure_class = "TRANSIENT"
                last_error = str(exc)
                if attempt < retries:
                    attempt += 1
                    execution.retry_count = attempt
                    await asyncio.sleep(min(0.05 * (2 ** (attempt - 1)), 0.5))
                    continue
                execution.status = "FAILED"
                break
            except Exception as exc:
                failure_class = "PERMANENT"
                last_error = str(exc)
                execution.status = "FAILED"
                break

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        execution.duration_ms = duration_ms
        execution.completed_at = utc_now()

        if run_result is not None:
            execution.status = "COMPLETED"
            execution.actions_proposed_json = run_result.actions_proposed
            execution.actions_executed_json = run_result.actions_executed
            execution.estimated_financial_impact_inr = run_result.estimated_financial_impact_inr
            execution.requires_human_approval = run_result.requires_human_approval
            execution.simulated = run_result.simulated
            step = AgentExecutionStep(
                execution_id=execution.id,
                step_number=1,
                node_name=agent.name,
                status="COMPLETED",
                input_json={"trigger_type": trigger_type, "trigger_reference": trigger_reference},
                output_json={"summary": run_result.summary, **run_result.output_payload},
                duration_ms=duration_ms,
                started_at=started_at,
                completed_at=execution.completed_at,
            )
            session.add(step)
            await session.flush()

            for tc in run_result.tool_calls:
                session.add(
                    AgentToolCall(
                        execution_id=execution.id,
                        step_id=step.id,
                        tool_name=tc.get("tool_name", "ops_internal"),
                        tool_server="autonomous_ops_mcp",
                        request_payload=tc.get("input", {}),
                        response_payload=tc.get("output", {}),
                        status=tc.get("status", "SUCCESS"),
                        duration_ms=tc.get("duration_ms", 0),
                        error_message=tc.get("error_message"),
                    )
                )
        else:
            execution.failure_class = failure_class
            execution.error_message = last_error
            execution.dead_lettered = True
            session.add(
                SystemEvent(
                    event_type="OPS_AGENT_DEAD_LETTER",
                    event_source=agent.name,
                    severity="ERROR",
                    correlation_id=str(execution.id),
                    payload={
                        "agent_name": agent.name,
                        "failure_class": failure_class,
                        "retry_count": execution.retry_count,
                        "error": last_error,
                    },
                    processed=False,
                )
            )

        await self.write_audit(
            session,
            actor_type="AGENT",
            actor_id=actor_id,
            action=f"OPS_AGENT_EXEC_{execution.status}",
            resource_type="AGENT_EXECUTION",
            resource_id=str(execution.id),
            after_state={
                "agent_name": agent.name,
                "status": execution.status,
                "trigger_type": trigger_type,
                "requires_human_approval": execution.requires_human_approval,
                "dead_lettered": execution.dead_lettered,
            },
        )
        await session.commit()

        loaded = (
            await session.execute(
                select(AgentExecution)
                .where(AgentExecution.id == execution.id)
                .options(selectinload(AgentExecution.tool_calls))
            )
        ).scalar_one()
        return self.to_execution_read(loaded, replayed=False)

    # ------------------------------------------------------------------
    # Unified Human Approval Governance Queue
    # ------------------------------------------------------------------

    async def create_approval(
        self,
        session: AsyncSession,
        *,
        agent_name: str,
        action_type: str,
        resource_type: str,
        resource_id: str,
        title: str,
        summary: str,
        risk_level: str,
        requested_by: str,
        estimated_financial_impact_inr: Decimal | None = None,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> OperationsApproval:
        if idempotency_key:
            existing = (
                await session.execute(
                    select(OperationsApproval).where(
                        OperationsApproval.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

        approval = OperationsApproval(
            approval_number=f"APR-{utc_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
            agent_name=agent_name,
            action_type=action_type,
            resource_type=resource_type,
            resource_id=resource_id,
            title=title,
            summary=summary,
            risk_level=risk_level,
            estimated_financial_impact_inr=estimated_financial_impact_inr,
            payload_json=payload or {},
            status="PENDING",
            requested_by=requested_by,
            idempotency_key=idempotency_key,
        )
        session.add(approval)
        await session.flush()
        return approval

    async def list_approvals(
        self,
        session: AsyncSession,
        *,
        status: str | None = None,
        agent_name: str | None = None,
        limit: int = 50,
    ) -> list[OpsApprovalRead]:
        stmt = (
            select(OperationsApproval).order_by(OperationsApproval.created_at.desc()).limit(limit)
        )
        if status:
            stmt = stmt.where(OperationsApproval.status == status)
        if agent_name:
            stmt = stmt.where(OperationsApproval.agent_name == agent_name)
        rows = list((await session.execute(stmt)).scalars().all())
        return [OpsApprovalRead.model_validate(r) for r in rows]

    async def decide_approval(
        self,
        session: AsyncSession,
        approval_id: uuid.UUID,
        *,
        approved: bool,
        decided_by: str,
        notes: str | None = None,
    ) -> OpsApprovalRead:
        approval = (
            await session.execute(
                select(OperationsApproval)
                .where(OperationsApproval.id == approval_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if approval is None:
            raise AppError(
                "Approval item not found.", error_code="APPROVAL_NOT_FOUND", status_code=404
            )
        if approval.status != "PENDING":
            raise AppError(
                f"Approval {approval.approval_number} is already '{approval.status}'.",
                error_code="APPROVAL_ALREADY_DECIDED",
                status_code=409,
            )

        now = utc_now()
        approval.status = "APPROVED" if approved else "REJECTED"
        approval.decided_by = decided_by
        approval.decision_notes = notes
        approval.decided_at = now

        # Cascade decision safely to linked operational resources
        if approval.resource_type == "REMEDIATION_ACTION":
            rem = (
                await session.execute(
                    select(OperationsRemediationAction).where(
                        OperationsRemediationAction.id == uuid.UUID(approval.resource_id)
                    )
                )
            ).scalar_one_or_none()
            if rem is not None:
                rem.status = "EXECUTED" if approved else "REJECTED"
                rem.executed_by = decided_by
                rem.executed_at = now
                rem.result_json = {
                    "approved": approved,
                    "decided_by": decided_by,
                    "notes": notes,
                    "simulated": True,
                    "message": (
                        "Human-approved high-impact remediation recorded (local simulator; "
                        "no live production host mutated)."
                        if approved
                        else "Remediation rejected by human operator."
                    ),
                }
                inc = (
                    await session.execute(
                        select(OperationsIncident).where(OperationsIncident.id == rem.incident_id)
                    )
                ).scalar_one_or_none()
                if inc is not None:
                    tl = list(inc.timeline_json or [])
                    tl.append(
                        {
                            "timestamp": now.isoformat(),
                            "event": f"REMEDIATION_{rem.status}",
                            "actor": decided_by,
                            "details": f"{rem.action_type}: {notes or rem.status}",
                        }
                    )
                    inc.timeline_json = tl

        elif approval.resource_type == "MERCHANT_ONBOARDING_JOB":
            job = (
                await session.execute(
                    select(MerchantOnboardingJob).where(
                        MerchantOnboardingJob.id == uuid.UUID(approval.resource_id)
                    )
                )
            ).scalar_one_or_none()
            if job is not None:
                job.reviewed_by = decided_by
                job.reviewed_at = now
                if approved:
                    job.status = "ACTIVE"
                    job.activated_at = now
                    merchant = (
                        await session.execute(
                            select(Merchant).where(Merchant.id == job.merchant_id)
                        )
                    ).scalar_one_or_none()
                    if merchant is not None:
                        merchant.status = "ACTIVE"
                        merchant.is_verified = True
                else:
                    job.status = "REJECTED"

        elif approval.resource_type == "GROWTH_CAMPAIGN":
            camp = (
                await session.execute(
                    select(GrowthCampaign).where(
                        GrowthCampaign.id == uuid.UUID(approval.resource_id)
                    )
                )
            ).scalar_one_or_none()
            if camp is not None:
                if approved:
                    camp.status = "APPROVED"
                    camp.approved_by = decided_by
                    camp.approved_at = now
                else:
                    camp.status = "REJECTED"

        await self.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=decided_by,
            action="OPS_APPROVAL_APPROVED" if approved else "OPS_APPROVAL_REJECTED",
            resource_type="OPERATIONS_APPROVAL",
            resource_id=str(approval.id),
            before_state={"status": "PENDING"},
            after_state={
                "status": approval.status,
                "resource_type": approval.resource_type,
                "resource_id": approval.resource_id,
            },
            metadata={"notes": notes},
        )
        await session.commit()
        await session.refresh(approval)
        return OpsApprovalRead.model_validate(approval)
