from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

OpsRole = Literal[
    "OPS_ADMIN",
    "SRE_ENGINEER",
    "CATALOG_OPS",
    "GROWTH_OPS",
    "FINANCE_OPS",
    "OPS_VIEWER",
]

IncidentSeverity = Literal["P1", "P2", "P3", "P4"]
IncidentStatus = Literal["OPEN", "ACKNOWLEDGED", "MITIGATING", "RESOLVED"]
RemediationRiskLevel = Literal["SAFE", "HIGH_IMPACT", "DESTRUCTIVE"]

MerchantOnboardingStatus = Literal[
    "PENDING",
    "VALIDATING",
    "APPROVED",
    "REJECTED",
    "NEEDS_REVIEW",
    "ACTIVE",
]

GrowthCampaignType = Literal[
    "ABANDONED_CART",
    "REORDER_REMINDER",
    "PRODUCT_RECOMMENDATION",
    "PERSONALIZED_COUPON",
    "MERCHANT_PROMO",
]

RiskReviewStatus = Literal[
    "PENDING_REVIEW",
    "UNDER_INVESTIGATION",
    "CONFIRMED_RISK",
    "CLEARED",
    "ESCALATED",
]


# ----------------------------------------------------------------------
# Operations Overview, Control Plane & Agent Registry
# ----------------------------------------------------------------------


class OpsControlRead(BaseModel):
    global_kill_switch: bool
    kill_switch_reason: str | None = None
    kill_switch_updated_by: str | None = None
    disabled_integrations: list[str] = Field(default_factory=list)
    fallback_overrides: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime | None = None


class GlobalKillSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    reason: str = Field(min_length=3, max_length=500)


class OpsAgentRead(BaseModel):
    id: uuid.UUID
    name: str
    display_name: str
    description: str
    agent_type: str
    is_active: bool
    is_paused: bool
    paused_reason: str | None = None
    config_json: dict[str, Any] = Field(default_factory=dict)
    recent_execution_count: int = 0
    last_execution_status: str | None = None
    last_execution_at: datetime | None = None


class OpsAgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trigger_type: Literal["MANUAL", "SCHEDULED", "EVENT"] = "MANUAL"
    trigger_reference: str | None = Field(default=None, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)


class OpsAgentPauseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=500)


class OpsToolCallRead(BaseModel):
    id: uuid.UUID
    tool_name: str
    status: str
    duration_ms: int | None = None
    request_payload: dict[str, Any] = Field(default_factory=dict)
    response_payload: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    called_at: datetime


class OpsExecutionRead(BaseModel):
    id: uuid.UUID
    agent_definition_id: uuid.UUID
    agent_name: str
    status: str
    trigger_type: str | None = None
    trigger_reference: str | None = None
    idempotency_key: str | None = None
    user_request: str
    duration_ms: int | None = None
    retry_count: int = 0
    failure_class: str | None = None
    dead_lettered: bool = False
    actions_proposed_json: list[dict[str, Any]] = Field(default_factory=list)
    actions_executed_json: list[dict[str, Any]] = Field(default_factory=list)
    estimated_financial_impact_inr: Decimal | None = None
    requires_human_approval: bool = False
    simulated: bool = True
    error_message: str | None = None
    idempotency_replayed: bool = False
    started_at: datetime
    completed_at: datetime | None = None
    tool_calls: list[OpsToolCallRead] = Field(default_factory=list)


class OpsOverviewResponse(BaseModel):
    control: OpsControlRead
    agents: list[OpsAgentRead]
    open_incidents: int
    p1_p2_incidents: int
    pending_approvals: int
    pending_risk_findings: int
    active_campaigns: int
    latest_reconciliation_status: str | None = None
    runtime_metrics: dict[str, Any]
    simulated_integrations_notice: str = (
        "Local simulators active for failure injection, notifications, and external "
        "settlement/ONDC adapters; no live production infrastructure mutations are executed."
    )


# ----------------------------------------------------------------------
# SRE & DevOps Incidents + Remediation
# ----------------------------------------------------------------------


class RemediationActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_id: uuid.UUID
    approval_id: uuid.UUID | None = None
    action_type: str
    risk_level: str
    status: str
    requires_human_approval: bool
    description: str
    parameters_json: dict[str, Any] = Field(default_factory=dict)
    result_json: dict[str, Any] = Field(default_factory=dict)
    executed_by: str | None = None
    executed_at: datetime | None = None
    simulated: bool = True
    created_at: datetime


class IncidentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    incident_number: str
    severity: str
    status: str
    title: str
    detection_source: str
    affected_component: str
    probable_root_cause: str
    recommended_actions_json: list[dict[str, Any]] = Field(default_factory=list)
    metrics_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    timeline_json: list[dict[str, Any]] = Field(default_factory=list)
    simulated: bool = True
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    resolution_summary: str | None = None
    remediations: list[RemediationActionRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class IncidentListResponse(BaseModel):
    total: int
    incidents: list[IncidentRead]


class IncidentAcknowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=500)


class IncidentResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_summary: str = Field(min_length=3, max_length=1000)


class IncidentRemediateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(min_length=2, max_length=80)
    parameters: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=500)


class SimulateFailureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failure_type: Literal[
        "HTTP_5XX_SPIKE",
        "LLM_PROVIDER_FAILURE",
        "WEBHOOK_FAILURE",
        "CATALOG_INGESTION_FAILURE",
        "ADAPTER_TIMEOUT",
        "REDIS_DEGRADED",
    ]
    component: str = Field(default="api_gateway", max_length=100)
    error_count: int = Field(default=8, ge=1, le=500)
    latency_ms: float = Field(default=1850.0, ge=0.0, le=60000.0)
    auto_run_sre: bool = True


# ----------------------------------------------------------------------
# Catalog & Merchant Onboarding
# ----------------------------------------------------------------------


class MerchantOnboardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_category: str | None = Field(default=None, max_length=100)
    feed_format: Literal["CSV", "JSON", "API"] = "CSV"
    endpoint_url: str | None = Field(default=None, max_length=512)
    auto_activate_if_valid: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)


class MerchantOnboardingJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    merchant_id: uuid.UUID
    onboarding_request_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None
    status: str
    business_category: str | None = None
    integration_type: str
    validation_checks_json: dict[str, Any] = Field(default_factory=dict)
    issues_json: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    activated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class CatalogAnalyzeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: uuid.UUID
    source_type: Literal["CSV", "JSON"] = "CSV"
    csv_content: str | None = None
    json_records: list[dict[str, Any]] | None = None
    ingest_accepted: bool = True
    price_anomaly_threshold_pct: Decimal | None = Field(
        default=None, ge=Decimal("5"), le=Decimal("90")
    )
    idempotency_key: str | None = Field(default=None, max_length=128)


class CatalogQualityReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    merchant_id: uuid.UUID
    import_job_id: uuid.UUID | None = None
    source_type: str
    total_records: int
    accepted_products: int
    rejected_products: int
    duplicate_products: int
    review_required_products: int
    price_anomalies: int
    missing_attributes: int
    prohibited_flagged: int
    counterfeit_flagged: int
    quality_score: Decimal
    processing_duration_ms: int
    findings_json: list[dict[str, Any]] = Field(default_factory=list)
    normalization_log_json: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class CatalogReportListResponse(BaseModel):
    total: int
    reports: list[CatalogQualityReportRead]


# ----------------------------------------------------------------------
# Growth & Margin Optimization
# ----------------------------------------------------------------------


class GrowthInsightsResponse(BaseModel):
    generated_at: datetime
    total_carts: int
    abandoned_carts: int
    abandonment_rate_pct: Decimal
    total_orders: int
    checkout_conversion_pct: Decimal
    repeat_customers: int
    average_order_value_inr: Decimal
    coupon_redemptions: int
    refund_rate_pct: Decimal
    cancellation_rate_pct: Decimal
    merchant_performance: list[dict[str, Any]]
    top_products: list[dict[str, Any]]
    retention_cohorts: list[dict[str, Any]]
    recommended_opportunities: list[str]
    guardrail_limits: dict[str, str]


class CampaignRecommendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campaign_type: GrowthCampaignType = "ABANDONED_CART"
    name: str | None = Field(default=None, max_length=200)
    target_cohort: str = Field(default="abandoned_cart_shoppers", max_length=100)
    merchant_id: uuid.UUID | None = None
    budget_cap_inr: Decimal = Field(default=Decimal("5000.00"), gt=Decimal("0"))
    discount_pct: Decimal = Field(default=Decimal("10.00"), ge=Decimal("0"), le=Decimal("80"))
    max_discount_per_order_inr: Decimal = Field(default=Decimal("500.00"), ge=Decimal("0"))
    max_discount_per_customer_inr: Decimal = Field(default=Decimal("1000.00"), ge=Decimal("0"))
    assumed_gross_margin_pct: Decimal = Field(
        default=Decimal("32.00"), ge=Decimal("0"), le=Decimal("95")
    )
    message_template: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class GrowthCampaignEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    campaign_id: uuid.UUID
    user_id: uuid.UUID | None = None
    event_type: str
    consent_verified: bool
    simulated: bool
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class GrowthCampaignRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    campaign_code: str
    name: str
    campaign_type: str
    target_cohort: str
    merchant_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None
    status: str
    currency: str
    budget_cap_inr: Decimal
    spent_inr: Decimal
    discount_pct: Decimal
    max_discount_per_order_inr: Decimal
    max_discount_per_customer_inr: Decimal
    estimated_margin_pct: Decimal
    min_margin_pct: Decimal
    guardrail_passed: bool
    guardrail_notes: str | None = None
    message_template: str
    target_user_ids_json: list[str] = Field(default_factory=list)
    approved_by: str | None = None
    approved_at: datetime | None = None
    activated_at: datetime | None = None
    simulated: bool = True
    events: list[GrowthCampaignEventRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class GrowthCampaignListResponse(BaseModel):
    total: int
    campaigns: list[GrowthCampaignRead]


class CampaignDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=500)


# ----------------------------------------------------------------------
# Finance & Fraud Sentinel
# ----------------------------------------------------------------------


class ReconciliationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_days: int = Field(default=30, ge=1, le=365)
    run_fraud_scan: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)


class ReconciliationItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_id: uuid.UUID
    record_type: str
    reference_id: str
    order_id: uuid.UUID | None = None
    payment_id: uuid.UUID | None = None
    refund_id: uuid.UUID | None = None
    status: str
    expected_amount_inr: Decimal
    actual_amount_inr: Decimal
    discrepancy_inr: Decimal
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ReconciliationBatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_number: str
    period_start: datetime
    period_end: datetime
    status: str
    total_orders: int
    total_captured_payments: int
    total_refunds: int
    total_settlement_records: int
    matched_records: int
    unmatched_records: int
    total_discrepancy_inr: Decimal
    summary_json: dict[str, Any] = Field(default_factory=dict)
    items: list[ReconciliationItemRead] = Field(default_factory=list)
    created_at: datetime


class ReconciliationBatchListResponse(BaseModel):
    total: int
    batches: list[ReconciliationBatchRead]


class FraudRiskFindingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    finding_number: str
    rule_id: str
    entity_type: str
    entity_id: str
    label: str
    severity: str
    evidence_json: dict[str, Any] = Field(default_factory=dict)
    recommended_action: str
    review_status: str
    detected_at: datetime
    reviewed_by: str | None = None
    review_notes: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime


class FraudRiskFindingListResponse(BaseModel):
    total: int
    findings: list[FraudRiskFindingRead]


class RiskFindingReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_status: Literal["UNDER_INVESTIGATION", "CONFIRMED_RISK", "CLEARED", "ESCALATED"]
    review_notes: str = Field(min_length=3, max_length=1000)


# ----------------------------------------------------------------------
# Unified Human Approvals
# ----------------------------------------------------------------------


class OpsApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    approval_number: str
    agent_name: str
    action_type: str
    resource_type: str
    resource_id: str
    title: str
    summary: str
    risk_level: str
    estimated_financial_impact_inr: Decimal | None = None
    payload_json: dict[str, Any] = Field(default_factory=dict)
    status: str
    requested_by: str
    decided_by: str | None = None
    decision_notes: str | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OpsApprovalListResponse(BaseModel):
    total: int
    approvals: list[OpsApprovalRead]


class OpsApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=1000)
