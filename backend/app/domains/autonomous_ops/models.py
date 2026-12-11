from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    DEFAULT_CURRENCY,
    MONEY_TYPE,
    PERCENT_TYPE,
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class OperationsControl(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent autonomous operations control flags and global kill switch."""

    __tablename__ = "operations_controls"

    control_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    global_kill_switch: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    kill_switch_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    kill_switch_updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disabled_integrations_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    fallback_overrides_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class OperationsApproval(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Unified human-in-the-loop governance queue for high-impact ops actions."""

    __tablename__ = "operations_approvals"
    __table_args__ = (
        CheckConstraint(
            "risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="valid_ops_approval_risk",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="valid_ops_approval_status",
        ),
        Index("ix_ops_approvals_status_created", "status", "created_at"),
    )

    approval_number: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="HIGH", server_default="HIGH"
    )
    estimated_financial_impact_inr: Mapped[Decimal | None] = mapped_column(
        MONEY_TYPE, nullable=True
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default="PENDING", index=True
    )
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )


class OperationsIncident(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """SRE & DevOps operational incident tracked with severity, RCA, and timeline."""

    __tablename__ = "operations_incidents"
    __table_args__ = (
        CheckConstraint("severity IN ('P1', 'P2', 'P3', 'P4')", name="valid_incident_severity"),
        CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'MITIGATING', 'RESOLVED')",
            name="valid_incident_status",
        ),
        Index("ix_ops_incidents_status_sev", "status", "severity"),
    )

    incident_number: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    severity: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", server_default="OPEN", index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    detection_source: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    affected_component: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    probable_root_cause: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_actions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    metrics_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    timeline_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    acknowledged_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    remediations: Mapped[list[OperationsRemediationAction]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )


class OperationsRemediationAction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Deterministic safe or approval-gated remediation action linked to an incident."""

    __tablename__ = "operations_remediation_actions"
    __table_args__ = (
        CheckConstraint(
            "risk_level IN ('SAFE', 'HIGH_IMPACT', 'DESTRUCTIVE')",
            name="valid_remediation_risk_level",
        ),
        CheckConstraint(
            "status IN ('PROPOSED', 'AWAITING_APPROVAL', 'EXECUTED', 'REJECTED', 'FAILED')",
            name="valid_remediation_status",
        ),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("operations_incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("operations_approvals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    risk_level: Mapped[str] = mapped_column(String(24), nullable=False, default="SAFE")
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PROPOSED", server_default="PROPOSED", index=True
    )
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    result_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    executed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    incident: Mapped[OperationsIncident] = relationship(back_populates="remediations")


class MerchantOnboardingJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Automated merchant onboarding validation state machine."""

    __tablename__ = "merchant_onboarding_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'VALIDATING', 'APPROVED', 'REJECTED', 'NEEDS_REVIEW', 'ACTIVE')",
            name="valid_merchant_onboarding_job_status",
        ),
        Index("ix_merchant_onboarding_jobs_merchant_status", "merchant_id", "status"),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    onboarding_request_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchant_onboarding_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("operations_approvals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default="PENDING", index=True
    )
    business_category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    integration_type: Mapped[str] = mapped_column(String(32), nullable=False)
    validation_checks_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    issues_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )


class CatalogQualityReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Catalog onboarding normalization, anomaly, and compliance report."""

    __tablename__ = "catalog_quality_reports"
    __table_args__ = (
        CheckConstraint("total_records >= 0", name="non_neg_cqr_total"),
        CheckConstraint("quality_score >= 0 AND quality_score <= 100", name="valid_cqr_score"),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    import_job_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("catalog_import_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="CSV")
    total_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted_products: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_products: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_products: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    review_required_products: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price_anomalies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    missing_attributes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prohibited_flagged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    counterfeit_flagged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("100.00")
    )
    processing_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    findings_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    normalization_log_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )


class GrowthCampaign(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Margin-guarded growth and retention campaign recommendation."""

    __tablename__ = "growth_campaigns"
    __table_args__ = (
        CheckConstraint(
            "campaign_type IN ('ABANDONED_CART', 'REORDER_REMINDER', "
            "'PRODUCT_RECOMMENDATION', 'PERSONALIZED_COUPON', 'MERCHANT_PROMO')",
            name="valid_growth_campaign_type",
        ),
        CheckConstraint(
            "status IN ('RECOMMENDED', 'PENDING_APPROVAL', 'APPROVED', "
            "'ACTIVE', 'PAUSED', 'COMPLETED', 'REJECTED')",
            name="valid_growth_campaign_status",
        ),
        CheckConstraint("budget_cap_inr >= 0", name="non_neg_campaign_budget"),
        CheckConstraint("spent_inr >= 0", name="non_neg_campaign_spent"),
        CheckConstraint("discount_pct >= 0 AND discount_pct <= 80", name="valid_campaign_discount"),
    )

    campaign_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    campaign_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    target_cohort: Mapped[str] = mapped_column(String(100), nullable=False)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("operations_approvals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING_APPROVAL", server_default="PENDING_APPROVAL"
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default=DEFAULT_CURRENCY, server_default=DEFAULT_CURRENCY
    )
    budget_cap_inr: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    spent_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    discount_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    max_discount_per_order_inr: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    max_discount_per_customer_inr: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    estimated_margin_pct: Mapped[Decimal] = mapped_column(PERCENT_TYPE, nullable=False)
    min_margin_pct: Mapped[Decimal] = mapped_column(PERCENT_TYPE, nullable=False)
    guardrail_passed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    guardrail_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_template: Mapped[str] = mapped_column(Text, nullable=False)
    target_user_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    events: Mapped[list[GrowthCampaignEvent]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )


class GrowthCampaignEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only delivery and DPDP consent audit event for a growth campaign."""

    __tablename__ = "growth_campaign_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('APPROVED', 'ACTIVATED', 'SENT_SIMULATED', "
            "'SKIPPED_NO_CONSENT', 'BUDGET_CAPPED', 'PAUSED')",
            name="valid_growth_campaign_event_type",
        ),
    )

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("growth_campaigns.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    consent_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    campaign: Mapped[GrowthCampaign] = relationship(back_populates="events")


class FinanceReconciliationBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Deterministic financial reconciliation run across orders, payments, refunds & webhooks."""

    __tablename__ = "finance_reconciliation_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('COMPLETED', 'DISCREPANCY_FOUND', 'FAILED')",
            name="valid_reconciliation_batch_status",
        ),
    )

    batch_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    total_orders: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_captured_payments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_refunds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_settlement_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unmatched_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_discrepancy_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    items: Mapped[list[FinanceReconciliationItem]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )


class FinanceReconciliationItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Granular reconciliation finding for a single order, payment, refund, or webhook."""

    __tablename__ = "finance_reconciliation_items"
    __table_args__ = (
        CheckConstraint(
            "status IN ('MATCHED', 'UNMATCHED', 'DISCREPANCY', 'DUPLICATE')",
            name="valid_reconciliation_item_status",
        ),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("finance_reconciliation_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    record_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    reference_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="SET NULL"),
        nullable=True,
    )
    refund_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("refunds.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    expected_amount_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00")
    )
    actual_amount_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00")
    )
    discrepancy_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00")
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    batch: Mapped[FinanceReconciliationBatch] = relationship(back_populates="items")


class FraudRiskFinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explainable deterministic RISK_FLAGGED anomaly requiring human investigation."""

    __tablename__ = "fraud_risk_findings"
    __table_args__ = (
        CheckConstraint("severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')", name="valid_risk_sev"),
        CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'UNDER_INVESTIGATION', "
            "'CONFIRMED_RISK', 'CLEARED', 'ESCALATED')",
            name="valid_risk_review_status",
        ),
        Index("ix_fraud_risk_findings_rule_entity", "rule_id", "entity_id"),
    )

    finding_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    label: Mapped[str] = mapped_column(
        String(32), nullable=False, default="RISK_FLAGGED", server_default="RISK_FLAGGED"
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="PENDING_REVIEW",
        server_default="PENDING_REVIEW",
        index=True,
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
