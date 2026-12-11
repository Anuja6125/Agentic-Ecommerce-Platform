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
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    DEFAULT_CURRENCY,
    MONEY_TYPE,
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class PriceAlert(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Autonomous price-drop and restock watcher configured by a shopper or agent."""

    __tablename__ = "price_alerts"
    __table_args__ = (
        CheckConstraint("target_price IS NULL OR target_price > 0", name="positive_target_price"),
        CheckConstraint(
            "last_checked_price IS NULL OR last_checked_price >= 0",
            name="non_neg_last_checked_price",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'TRIGGERED', 'PAUSED', 'EXPIRED', 'CANCELLED')",
            name="valid_price_alert_status",
        ),
        CheckConstraint(
            "rule_type IN ('PRICE_DROP', 'RESTOCK', 'BOTH')",
            name="valid_price_alert_rule_type",
        ),
        CheckConstraint(
            "auto_order_max_inr IS NULL OR auto_order_max_inr > 0",
            name="positive_auto_order_max_inr",
        ),
        CheckConstraint("trigger_count >= 0", name="non_neg_trigger_count"),
        CheckConstraint("retry_count >= 0", name="non_neg_retry_count"),
        Index("ix_price_alerts_product_status", "product_id", "status"),
        Index("ix_price_alerts_status_locked", "status", "locked_until"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_variant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rule_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PRICE_DROP", server_default="PRICE_DROP", index=True
    )
    target_price: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    notification_channels: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["IN_APP"],
        server_default=text("'[\"IN_APP\"]'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ACTIVE", server_default="ACTIVE", index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_checked_price: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_in_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_triggered_price: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    last_triggered_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    trigger_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_by_worker: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    auto_order_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    auto_order_max_inr: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    auto_order_consent_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    auto_order_payment_auth_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Omnichannel outbound notification log (Email, SMS, WhatsApp, Push, In-App)."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('EMAIL', 'SMS', 'WHATSAPP', 'PUSH', 'IN_APP')",
            name="valid_notification_channel",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'SENT', 'DELIVERED', 'READ', 'FAILED')",
            name="valid_notification_status",
        ),
        Index("ix_notifications_user_status", "user_id", "status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="PENDING", server_default="PENDING", index=True
    )
    reference_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(
        String(192), nullable=True, unique=True, index=True
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Customer support issue and escalation tracking."""

    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT')",
            name="valid_ticket_priority",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'IN_PROGRESS', 'WAITING_ON_USER', 'RESOLVED', 'CLOSED')",
            name="valid_ticket_status",
        ),
        Index("ix_support_tickets_user_status", "user_id", "status"),
    )

    ticket_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(
        String(16), nullable=False, default="MEDIUM", server_default="MEDIUM"
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", server_default="OPEN", index=True
    )
    assigned_to: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MerchantOnboardingRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Self-service or autonomous merchant KYC and onboarding workflow record."""

    __tablename__ = "merchant_onboarding_requests"
    __table_args__ = (
        CheckConstraint(
            "integration_type IN ('ONDC', 'SHOPIFY', 'WOOCOMMERCE', 'DIRECT_D2C', 'DEMO_MERCHANT')",
            name="valid_onboarding_integration_type",
        ),
        CheckConstraint(
            "status IN ('SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'ONBOARDED')",
            name="valid_onboarding_status",
        ),
    )

    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    business_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    contact_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    gstin: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    integration_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="SUBMITTED", server_default="SUBMITTED", index=True
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CatalogImportJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Batch catalog ingestion and merchant inventory sync job tracker."""

    __tablename__ = "catalog_import_jobs"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('CSV', 'JSON', 'ONDC_SYNC', "
            "'SHOPIFY_SYNC', 'WOOCOMMERCE_SYNC', 'API')",
            name="valid_import_source_type",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'PARTIAL_SUCCESS', 'FAILED')",
            name="valid_import_job_status",
        ),
        CheckConstraint("total_records >= 0", name="non_neg_total_records"),
        CheckConstraint("processed_records >= 0", name="non_neg_processed_records"),
        CheckConstraint("failed_records >= 0", name="non_neg_failed_records"),
        Index("ix_catalog_import_jobs_merchant_status", "merchant_id", "status"),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_uri: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="QUEUED", server_default="QUEUED", index=True
    )
    total_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    processed_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    failed_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only security, guardrail, and state-change audit log."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('USER', 'AGENT', 'SYSTEM', 'MERCHANT', 'ADMIN')",
            name="valid_audit_actor_type",
        ),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
        Index("ix_audit_logs_actor_created", "actor_type", "actor_id", "created_at"),
    )

    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class SystemEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Platform-wide asynchronous domain event outbox and operational telemetry."""

    __tablename__ = "system_events"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')",
            name="valid_event_severity",
        ),
        Index("ix_system_events_type_processed", "event_type", "processed"),
    )

    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    event_source: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INFO", server_default="INFO"
    )
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    processed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"), index=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
