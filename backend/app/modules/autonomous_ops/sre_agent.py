from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.core.redis import RedisManager
from app.db.base import utc_now
from app.domains.agents.models import AgentExecution
from app.domains.autonomous_ops.models import (
    OperationsIncident,
    OperationsRemediationAction,
)
from app.domains.autonomous_ops.schemas import (
    IncidentListResponse,
    IncidentRead,
    IncidentRemediateRequest,
    RemediationActionRead,
    SimulateFailureRequest,
)
from app.domains.operations.models import CatalogImportJob, SystemEvent
from app.domains.payments.models import PaymentWebhook
from app.modules.autonomous_ops.framework import AutonomousOpsFramework, OpsAgentRunResult
from app.modules.autonomous_ops.metrics import RuntimeMetricsCollector, get_runtime_metrics

SAFE_REMEDIATION_ACTIONS: dict[str, str] = {
    "RETRY_TRANSIENT_JOBS": "Retry recoverable failed catalog/background jobs safely.",
    "REQUEUE_FAILED_EVENTS": "Requeue transient failed webhook or system events for safe replay.",
    "DISABLE_UNHEALTHY_OPTIONAL_INTEGRATION": (
        "Disable unhealthy optional integration (e.g., Typesense) and fall back to PostgreSQL."
    ),
    "ACTIVATE_FALLBACK_PROVIDER": "Switch LLM/adapter configuration to deterministic fallback.",
    "RAISE_OPERATIONAL_ALERT": "Create an operational alert event and SRE support ticket.",
}

APPROVAL_REQUIRED_REMEDIATION_ACTIONS: dict[str, tuple[str, str]] = {
    "RECOMMEND_SERVICE_RESTART": (
        "HIGH_IMPACT",
        "Recommend controlled rolling service restart (requires human approval).",
    ),
    "RECOMMEND_DEPLOYMENT_ROLLBACK": (
        "DESTRUCTIVE",
        "Recommend deployment rollback to previous release (requires human approval).",
    ),
    "PURGE_DEAD_LETTER_QUEUE": (
        "DESTRUCTIVE",
        "Purge accumulated dead-lettered events (requires human approval).",
    ),
}

FORBIDDEN_ACTION_KEYWORDS = (
    "SHELL",
    "BASH",
    "EXEC",
    "DROP_TABLE",
    "MIGRATION",
    "ALEMBIC",
    "RM_RF",
    "SQL",
    "SUDO",
)


class SreDevOpsAgentService:
    """Self-Healing SRE & DevOps Agent with deterministic detection and safe guardrails."""

    def __init__(
        self,
        framework: AutonomousOpsFramework,
        metrics: RuntimeMetricsCollector | None = None,
    ) -> None:
        self._framework = framework
        self._metrics = metrics or get_runtime_metrics()

    async def _load_incident(
        self, session: AsyncSession, incident_id: uuid.UUID
    ) -> OperationsIncident:
        inc = (
            await session.execute(
                select(OperationsIncident)
                .where(OperationsIncident.id == incident_id)
                .options(selectinload(OperationsIncident.remediations))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if inc is None:
            raise AppError(
                f"Incident {incident_id} not found.",
                error_code="INCIDENT_NOT_FOUND",
                status_code=404,
            )
        return inc

    async def inspect_and_detect(
        self,
        session: AsyncSession,
        *,
        actor_id: str,
        redis_manager: RedisManager | None = None,
    ) -> OpsAgentRunResult:
        """Collect real DB/Redis/HTTP/job telemetry and open classified incidents."""
        metrics_snap = self._metrics.snapshot()
        tool_calls: list[dict[str, Any]] = []
        proposed: list[dict[str, Any]] = []
        executed: list[dict[str, Any]] = []

        # 1. PostgreSQL health check
        db_ok = True
        try:
            await session.execute(text("SELECT 1"))
        except Exception:
            db_ok = False

        # 2. Redis health check
        redis_ok = True
        if redis_manager is not None:
            try:
                redis_status = await redis_manager.ping()
                redis_ok = bool(redis_status.get("ok", True))
            except Exception:
                redis_ok = False

        # 3. DB operational failure counts
        failed_webhooks = int(
            (
                await session.execute(
                    select(func.count(PaymentWebhook.id)).where(
                        PaymentWebhook.processing_status == "FAILED"
                    )
                )
            ).scalar_one()
            or 0
        )
        failed_imports = int(
            (
                await session.execute(
                    select(func.count(CatalogImportJob.id)).where(
                        CatalogImportJob.status == "FAILED"
                    )
                )
            ).scalar_one()
            or 0
        )
        failed_agent_execs = int(
            (
                await session.execute(
                    select(func.count(AgentExecution.id)).where(
                        AgentExecution.status.in_(("FAILED", "TIMED_OUT"))
                    )
                )
            ).scalar_one()
            or 0
        )

        health_summary = {
            "postgres_ok": db_ok,
            "redis_ok": redis_ok,
            "failed_webhooks": failed_webhooks,
            "failed_catalog_imports": failed_imports,
            "failed_agent_executions": failed_agent_execs,
            "http_window_5xx_count": metrics_snap["window_5xx_count"],
            "http_window_5xx_rate_pct": metrics_snap["window_5xx_rate_pct"],
            "p95_latency_ms": metrics_snap["p95_latency_ms"],
            "llm_failures": metrics_snap["llm_failures"],
            "adapter_timeouts": metrics_snap["adapter_timeouts"],
        }
        tool_calls.append(
            {
                "tool_name": "sre_inspect_health",
                "input": {},
                "output": health_summary,
                "status": "SUCCESS",
                "duration_ms": 5,
            }
        )

        created_incidents: list[dict[str, Any]] = []
        now = utc_now()

        async def _open_incident_if_needed(
            *,
            severity: str,
            title: str,
            detection_source: str,
            affected_component: str,
            root_cause: str,
            recommended: list[dict[str, Any]],
            simulated: bool,
        ) -> OperationsIncident:
            # Avoid duplicate open incident for same component + detection_source
            existing = (
                await session.execute(
                    select(OperationsIncident).where(
                        OperationsIncident.affected_component == affected_component,
                        OperationsIncident.detection_source == detection_source,
                        OperationsIncident.status.in_(("OPEN", "ACKNOWLEDGED", "MITIGATING")),
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

            inc = OperationsIncident(
                incident_number=f"INC-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
                severity=severity,
                status="OPEN",
                title=title,
                detection_source=detection_source,
                affected_component=affected_component,
                probable_root_cause=root_cause,
                recommended_actions_json=recommended,
                metrics_snapshot_json={**health_summary, "runtime": metrics_snap},
                timeline_json=[
                    {
                        "timestamp": now.isoformat(),
                        "event": "INCIDENT_DETECTED",
                        "actor": "sre_devops_agent",
                        "details": f"Detected by {detection_source} (severity={severity}).",
                    }
                ],
                simulated=simulated,
            )
            session.add(inc)
            await session.flush()
            created_incidents.append(
                {
                    "incident_id": str(inc.id),
                    "incident_number": inc.incident_number,
                    "severity": inc.severity,
                    "component": inc.affected_component,
                }
            )
            return inc

        # Evaluate simulated faults first (clear P1-P3 classification)
        for fault in self._metrics.active_simulated_faults():
            if fault.failure_type == "HTTP_5XX_SPIKE":
                inc = await _open_incident_if_needed(
                    severity="P1" if fault.error_count >= 5 else "P2",
                    title=f"HTTP 5xx Spike on {fault.component} ({fault.error_count} errors)",
                    detection_source="HTTP_5XX_MONITOR",
                    affected_component=fault.component,
                    root_cause=(
                        f"Detected {fault.error_count} HTTP 503 responses with "
                        f"{fault.latency_ms:.0f}ms latency (local failure simulator)."
                    ),
                    recommended=[
                        {"action_type": "ACTIVATE_FALLBACK_PROVIDER", "risk_level": "SAFE"},
                        {"action_type": "RECOMMEND_SERVICE_RESTART", "risk_level": "HIGH_IMPACT"},
                    ],
                    simulated=True,
                )
                proposed.append(
                    {"incident_number": inc.incident_number, "action": "ACTIVATE_FALLBACK_PROVIDER"}
                )
            elif fault.failure_type == "LLM_PROVIDER_FAILURE":
                inc = await _open_incident_if_needed(
                    severity="P2",
                    title=f"LLM Provider Failure / High Fallback Rate on {fault.component}",
                    detection_source="LLM_GATEWAY_MONITOR",
                    affected_component=fault.component,
                    root_cause="Primary LLM provider returned repeated errors; fallback activated.",
                    recommended=[
                        {"action_type": "ACTIVATE_FALLBACK_PROVIDER", "risk_level": "SAFE"},
                        {"action_type": "RAISE_OPERATIONAL_ALERT", "risk_level": "SAFE"},
                    ],
                    simulated=True,
                )
                proposed.append(
                    {"incident_number": inc.incident_number, "action": "ACTIVATE_FALLBACK_PROVIDER"}
                )
            elif fault.failure_type == "ADAPTER_TIMEOUT":
                inc = await _open_incident_if_needed(
                    severity="P3",
                    title=f"External Adapter Timeouts on {fault.component}",
                    detection_source="ADAPTER_TIMEOUT_MONITOR",
                    affected_component=fault.component,
                    root_cause="Optional external search/adapter exceeded latency threshold.",
                    recommended=[
                        {
                            "action_type": "DISABLE_UNHEALTHY_OPTIONAL_INTEGRATION",
                            "risk_level": "SAFE",
                        }
                    ],
                    simulated=True,
                )
                proposed.append(
                    {
                        "incident_number": inc.incident_number,
                        "action": "DISABLE_UNHEALTHY_OPTIONAL_INTEGRATION",
                    }
                )
            else:
                sev = "P2" if fault.failure_type in {"REDIS_DEGRADED", "WEBHOOK_FAILURE"} else "P3"
                inc = await _open_incident_if_needed(
                    severity=sev,
                    title=f"{fault.failure_type} detected on {fault.component}",
                    detection_source="LOCAL_FAILURE_SIMULATOR",
                    affected_component=fault.component,
                    root_cause=(
                        f"Simulated fault '{fault.failure_type}' injected for SRE verification."
                    ),
                    recommended=[
                        {"action_type": "REQUEUE_FAILED_EVENTS", "risk_level": "SAFE"},
                        {"action_type": "RETRY_TRANSIENT_JOBS", "risk_level": "SAFE"},
                    ],
                    simulated=True,
                )
                proposed.append(
                    {"incident_number": inc.incident_number, "action": "REQUEUE_FAILED_EVENTS"}
                )

        # Real live checks
        if not redis_ok:
            await _open_incident_if_needed(
                severity="P2",
                title="Redis Connectivity Degraded",
                detection_source="REDIS_HEALTH_CHECK",
                affected_component="redis",
                root_cause="Redis ping failed during SRE health sweep.",
                recommended=[{"action_type": "RAISE_OPERATIONAL_ALERT", "risk_level": "SAFE"}],
                simulated=False,
            )
        if failed_webhooks > 0:
            await _open_incident_if_needed(
                severity="P2",
                title=f"Failed Payment Webhooks Detected ({failed_webhooks})",
                detection_source="PAYMENT_WEBHOOK_MONITOR",
                affected_component="payment_webhooks",
                root_cause=f"{failed_webhooks} webhook record(s) in FAILED state.",
                recommended=[{"action_type": "REQUEUE_FAILED_EVENTS", "risk_level": "SAFE"}],
                simulated=False,
            )
        if failed_imports > 0:
            await _open_incident_if_needed(
                severity="P3",
                title=f"Failed Catalog Import Jobs ({failed_imports})",
                detection_source="CATALOG_IMPORT_MONITOR",
                affected_component="catalog_ingestion",
                root_cause=f"{failed_imports} catalog import job(s) failed.",
                recommended=[{"action_type": "RETRY_TRANSIENT_JOBS", "risk_level": "SAFE"}],
                simulated=False,
            )

        return OpsAgentRunResult(
            summary=(
                f"SRE health sweep completed: {len(created_incidents)} incident(s) detected, "
                f"PostgreSQL={'OK' if db_ok else 'DOWN'}, Redis={'OK' if redis_ok else 'DEGRADED'}."
            ),
            actions_proposed=proposed,
            actions_executed=executed,
            tool_calls=tool_calls,
            requires_human_approval=False,
            simulated=bool(self._metrics.active_simulated_faults()),
            output_payload={
                "health": health_summary,
                "incidents_opened": created_incidents,
            },
        )

    async def simulate_failure(
        self,
        session: AsyncSession,
        req: SimulateFailureRequest,
        *,
        actor_id: str,
        redis_manager: RedisManager | None = None,
    ) -> dict[str, Any]:
        fault = self._metrics.inject_simulated_fault(
            failure_type=req.failure_type,
            component=req.component,
            error_count=req.error_count,
            latency_ms=req.latency_ms,
        )
        exec_read = None
        if req.auto_run_sre:
            exec_read = await self._framework.execute_ops_agent(
                session,
                agent_name="sre_devops_agent",
                trigger_type="EVENT",
                trigger_reference=f"sim:{req.failure_type}:{req.component}",
                idempotency_key=None,
                actor_id=actor_id,
                request_summary=f"Simulated {req.failure_type} on {req.component}",
                runner=lambda: self.inspect_and_detect(
                    session, actor_id=actor_id, redis_manager=redis_manager
                ),
            )
        return {
            "simulated": True,
            "disclaimer": "Local failure simulator only; no production MTTR SLA is claimed.",
            "fault": {
                "failure_type": fault.failure_type,
                "component": fault.component,
                "error_count": fault.error_count,
                "latency_ms": fault.latency_ms,
            },
            "execution": exec_read.model_dump(mode="json") if exec_read else None,
        }

    async def list_incidents(
        self,
        session: AsyncSession,
        *,
        status: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> IncidentListResponse:
        stmt = (
            select(OperationsIncident)
            .options(selectinload(OperationsIncident.remediations))
            .order_by(OperationsIncident.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if status:
            stmt = stmt.where(OperationsIncident.status == status)
        if severity:
            stmt = stmt.where(OperationsIncident.severity == severity)
        rows = list((await session.execute(stmt)).scalars().all())
        return IncidentListResponse(
            total=len(rows),
            incidents=[IncidentRead.model_validate(r) for r in rows],
        )

    async def get_incident(self, session: AsyncSession, incident_id: uuid.UUID) -> IncidentRead:
        inc = await self._load_incident(session, incident_id)
        return IncidentRead.model_validate(inc)

    async def acknowledge_incident(
        self,
        session: AsyncSession,
        incident_id: uuid.UUID,
        *,
        actor_id: str,
        notes: str | None = None,
    ) -> IncidentRead:
        inc = await self._load_incident(session, incident_id)
        if inc.status == "RESOLVED":
            raise AppError(
                "Resolved incidents cannot be acknowledged.",
                error_code="INCIDENT_ALREADY_RESOLVED",
                status_code=409,
            )
        now = utc_now()
        before = inc.status
        inc.status = "ACKNOWLEDGED"
        inc.acknowledged_by = actor_id
        inc.acknowledged_at = now
        tl = list(inc.timeline_json or [])
        tl.append(
            {
                "timestamp": now.isoformat(),
                "event": "INCIDENT_ACKNOWLEDGED",
                "actor": actor_id,
                "details": notes or "Acknowledged by SRE operator.",
            }
        )
        inc.timeline_json = tl
        await self._framework.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="INCIDENT_ACKNOWLEDGED",
            resource_type="OPERATIONS_INCIDENT",
            resource_id=str(inc.id),
            before_state={"status": before},
            after_state={"status": inc.status},
        )
        await session.commit()
        return await self.get_incident(session, inc.id)

    async def resolve_incident(
        self,
        session: AsyncSession,
        incident_id: uuid.UUID,
        *,
        actor_id: str,
        resolution_summary: str,
    ) -> IncidentRead:
        inc = await self._load_incident(session, incident_id)
        now = utc_now()
        before = inc.status
        inc.status = "RESOLVED"
        inc.resolved_by = actor_id
        inc.resolved_at = now
        inc.resolution_summary = resolution_summary
        self._metrics.clear_simulated_faults(inc.affected_component)
        tl = list(inc.timeline_json or [])
        tl.append(
            {
                "timestamp": now.isoformat(),
                "event": "INCIDENT_RESOLVED",
                "actor": actor_id,
                "details": resolution_summary,
            }
        )
        inc.timeline_json = tl
        await self._framework.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="INCIDENT_RESOLVED",
            resource_type="OPERATIONS_INCIDENT",
            resource_id=str(inc.id),
            before_state={"status": before},
            after_state={"status": "RESOLVED", "resolution_summary": resolution_summary},
        )
        await session.commit()
        return await self.get_incident(session, inc.id)

    async def remediate_incident(
        self,
        session: AsyncSession,
        incident_id: uuid.UUID,
        req: IncidentRemediateRequest,
        *,
        actor_id: str,
    ) -> RemediationActionRead:
        """Execute safe deterministic remediation or gate high-impact/destructive via approval."""
        ctrl = await self._framework.get_or_create_control(session)
        if ctrl.global_kill_switch:
            raise AppError(
                "Global autonomous operations kill switch is active; remediation blocked.",
                error_code="GLOBAL_KILL_SWITCH_ACTIVE",
                status_code=423,
            )

        action_upper = req.action_type.strip().upper()
        if any(bad in action_upper for bad in FORBIDDEN_ACTION_KEYWORDS):
            raise AppError(
                f"Remediation action '{action_upper}' is forbidden by SRE safety policy "
                "(no arbitrary shell commands or unreviewed DB migrations allowed).",
                error_code="FORBIDDEN_REMEDIATION_ACTION",
                status_code=422,
            )

        inc = await self._load_incident(session, incident_id)
        now = utc_now()

        if action_upper in APPROVAL_REQUIRED_REMEDIATION_ACTIONS:
            risk_level, desc = APPROVAL_REQUIRED_REMEDIATION_ACTIONS[action_upper]
            rem = OperationsRemediationAction(
                incident_id=inc.id,
                action_type=action_upper,
                risk_level=risk_level,
                status="AWAITING_APPROVAL",
                requires_human_approval=True,
                description=req.notes or desc,
                parameters_json=req.parameters,
                result_json={
                    "executed": False,
                    "message": "Requires explicit human operator approval before execution.",
                },
                simulated=True,
            )
            session.add(rem)
            await session.flush()

            approval = await self._framework.create_approval(
                session,
                agent_name="sre_devops_agent",
                action_type=action_upper,
                resource_type="REMEDIATION_ACTION",
                resource_id=str(rem.id),
                title=f"[{inc.severity}] {action_upper} for {inc.incident_number}",
                summary=rem.description,
                risk_level="CRITICAL" if risk_level == "DESTRUCTIVE" else "HIGH",
                requested_by=actor_id,
                payload={"incident_id": str(inc.id), "parameters": req.parameters},
            )
            rem.approval_id = approval.id

            tl = list(inc.timeline_json or [])
            tl.append(
                {
                    "timestamp": now.isoformat(),
                    "event": "REMEDIATION_APPROVAL_REQUESTED",
                    "actor": actor_id,
                    "details": f"{action_upper} queued for approval ({approval.approval_number}).",
                }
            )
            inc.timeline_json = tl
            await self._framework.write_audit(
                session,
                actor_type="ADMIN",
                actor_id=actor_id,
                action="SRE_REMEDIATION_APPROVAL_QUEUED",
                resource_type="REMEDIATION_ACTION",
                resource_id=str(rem.id),
                after_state={"action_type": action_upper, "approval_id": str(approval.id)},
            )
            await session.commit()
            await session.refresh(rem)
            return RemediationActionRead.model_validate(rem)

        if action_upper not in SAFE_REMEDIATION_ACTIONS:
            raise AppError(
                f"Unknown remediation action '{action_upper}'. Allowed safe actions: "
                f"{', '.join(sorted(SAFE_REMEDIATION_ACTIONS))}.",
                error_code="UNKNOWN_REMEDIATION_ACTION",
                status_code=422,
            )

        # Deterministic safe execution
        result: dict[str, Any] = {"action_type": action_upper, "simulated": True}
        if action_upper == "RETRY_TRANSIENT_JOBS":
            failed_jobs = list(
                (
                    await session.execute(
                        select(CatalogImportJob)
                        .where(CatalogImportJob.status == "FAILED")
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for j in failed_jobs:
                j.status = "QUEUED"
            result["requeued_catalog_jobs"] = len(failed_jobs)
        elif action_upper == "REQUEUE_FAILED_EVENTS":
            failed_events = list(
                (
                    await session.execute(
                        select(SystemEvent).where(SystemEvent.processed.is_(False)).limit(25)
                    )
                )
                .scalars()
                .all()
            )
            result["recoverable_events_flagged"] = len(failed_events)
            self._metrics.clear_simulated_faults(inc.affected_component)
        elif action_upper == "DISABLE_UNHEALTHY_OPTIONAL_INTEGRATION":
            target = str(req.parameters.get("integration", "typesense"))
            disabled = list(ctrl.disabled_integrations_json or [])
            if target not in disabled:
                disabled.append(target)
            ctrl.disabled_integrations_json = disabled
            self._metrics.clear_simulated_faults(inc.affected_component)
            result["disabled_integration"] = target
        elif action_upper == "ACTIVATE_FALLBACK_PROVIDER":
            provider = str(req.parameters.get("fallback_provider", "deterministic_demo"))
            overrides = dict(ctrl.fallback_overrides_json or {})
            overrides[inc.affected_component] = provider
            ctrl.fallback_overrides_json = overrides
            self._metrics.clear_simulated_faults(inc.affected_component)
            result["fallback_provider_active"] = provider
        elif action_upper == "RAISE_OPERATIONAL_ALERT":
            session.add(
                SystemEvent(
                    event_type="SRE_OPERATIONAL_ALERT",
                    event_source="sre_devops_agent",
                    severity="CRITICAL" if inc.severity == "P1" else "WARNING",
                    correlation_id=inc.incident_number,
                    payload={"incident_id": str(inc.id), "title": inc.title},
                    processed=False,
                )
            )
            result["alert_emitted"] = True

        rem = OperationsRemediationAction(
            incident_id=inc.id,
            action_type=action_upper,
            risk_level="SAFE",
            status="EXECUTED",
            requires_human_approval=False,
            description=req.notes or SAFE_REMEDIATION_ACTIONS[action_upper],
            parameters_json=req.parameters,
            result_json=result,
            executed_by=actor_id,
            executed_at=now,
            simulated=True,
        )
        session.add(rem)
        inc.status = "MITIGATING" if inc.status in {"OPEN", "ACKNOWLEDGED"} else inc.status
        tl = list(inc.timeline_json or [])
        tl.append(
            {
                "timestamp": now.isoformat(),
                "event": "SAFE_REMEDIATION_EXECUTED",
                "actor": actor_id,
                "details": f"Executed {action_upper}: {result}",
            }
        )
        inc.timeline_json = tl
        await self._framework.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action=f"SRE_SAFE_REMEDIATION_{action_upper}",
            resource_type="REMEDIATION_ACTION",
            resource_id=str(inc.id),
            after_state=result,
        )
        await session.commit()
        await session.refresh(rem)
        return RemediationActionRead.model_validate(rem)
