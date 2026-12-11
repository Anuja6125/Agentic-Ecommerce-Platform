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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    DEFAULT_CURRENCY,
    MONEY_TYPE,
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)

PAYMENT_STATUSES = (
    "CREATED",
    "INITIATED",
    "PENDING",
    "AUTHORIZED",
    "CAPTURED",
    "FAILED",
    "EXPIRED",
    "CANCELLED",
    "PARTIALLY_REFUNDED",
    "REFUNDED",
)
_PAYMENT_STATUS_SQL = ", ".join(f"'{s}'" for s in PAYMENT_STATUSES)


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Core payment intent / capture record. Never stores UPI PINs or raw card credentials."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(
            "provider IN ('RAZORPAY', 'PHONEPE', 'PAYU', 'CASHFREE', 'UPI_DIRECT', 'DEMO')",
            name="valid_payment_provider",
        ),
        CheckConstraint(
            "payment_method IN ('UPI', 'CARD', 'NETBANKING', 'WALLET', 'COD')",
            name="valid_payment_method",
        ),
        CheckConstraint(f"status IN ({_PAYMENT_STATUS_SQL})", name="valid_payment_status"),
        CheckConstraint("amount > 0", name="positive_payment_amount"),
        Index("ix_payments_order_status", "order_id", "status"),
        Index("ix_payments_user_created", "user_id", "created_at"),
    )

    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    checkout_session_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("checkout_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="RAZORPAY", server_default="RAZORPAY", index=True
    )
    payment_method: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UPI", server_default="UPI"
    )
    razorpay_order_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    provider_payment_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    transaction_reference: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="CREATED", server_default="CREATED", index=True
    )
    upi_vpa_masked: Mapped[str | None] = mapped_column(String(128), nullable=True)
    upi_flow: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    upi_app: Mapped[str | None] = mapped_column(String(32), nullable=True)
    intent_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    card_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    card_network: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    transactions: Mapped[list[PaymentTransaction]] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )
    webhooks: Mapped[list[PaymentWebhook]] = relationship(back_populates="payment")
    refunds: Mapped[list[Refund]] = relationship(back_populates="payment")
    settlements: Mapped[list[SettlementRecord]] = relationship(back_populates="payment")


class PaymentTransaction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Granular gateway transaction attempts (authorize, capture, void, refund)."""

    __tablename__ = "payment_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('AUTHORIZE', 'CAPTURE', 'VOID', 'REFUND', 'CHARGEBACK')",
            name="valid_transaction_type",
        ),
        CheckConstraint("status IN ('PENDING', 'SUCCESS', 'FAILED')", name="valid_txn_status"),
        CheckConstraint("amount > 0", name="positive_txn_amount"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    transaction_type: Mapped[str] = mapped_column(String(32), nullable=False)
    transaction_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    provider_transaction_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING", server_default="PENDING", index=True
    )
    redacted_response_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    payment: Mapped[Payment] = relationship(back_populates="transactions")


class PaymentWebhook(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Idempotent inbox for signed PSP / Razorpay webhook callbacks."""

    __tablename__ = "payment_webhooks"
    __table_args__ = (
        CheckConstraint(
            "processing_status IN ('RECEIVED', 'PROCESSING', 'PROCESSED', 'FAILED', 'IGNORED')",
            name="valid_webhook_processing_status",
        ),
        Index("ix_payment_webhooks_provider_status", "provider", "processing_status"),
    )

    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="RAZORPAY", server_default="RAZORPAY", index=True
    )
    event_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    razorpay_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="RECEIVED", server_default="RECEIVED", index=True
    )
    signature_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payment: Mapped[Payment | None] = relationship(back_populates="webhooks")


class Refund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Executed PSP refund record linked to a payment, order, and optional refund request."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_refund_amount"),
        CheckConstraint(
            "status IN ('REQUESTED', 'APPROVED', 'INITIATED', 'PROCESSING', "
            "'SUCCEEDED', 'FAILED', 'REJECTED')",
            name="valid_refund_status",
        ),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    refund_request_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("refund_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider_refund_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="INITIATED", server_default="INITIATED", index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    return_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("returns.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    cancellation_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    approval_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="AUTO_APPROVED",
        server_default="AUTO_APPROVED",
        index=True,
    )
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payment: Mapped[Payment] = relationship(back_populates="refunds")


class SettlementRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Multi-merchant split settlement ledger entry for a captured payment."""

    __tablename__ = "settlement_records"
    __table_args__ = (
        CheckConstraint("gross_amount >= 0", name="non_neg_gross_amount"),
        CheckConstraint("platform_fee >= 0", name="non_neg_platform_fee"),
        CheckConstraint("gst_on_fee >= 0", name="non_neg_gst_on_fee"),
        CheckConstraint("net_settlement_amount >= 0", name="non_neg_net_settlement"),
        CheckConstraint(
            "status IN ('PENDING', 'SCHEDULED', 'PROCESSING', 'SETTLED', 'FAILED', 'ON_HOLD')",
            name="valid_settlement_status",
        ),
        Index("ix_settlement_records_merchant_status", "merchant_id", "status"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    settlement_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    gross_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    platform_fee: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    gst_on_fee: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    net_settlement_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING", server_default="PENDING", index=True
    )
    utr_number: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payment: Mapped[Payment] = relationship(back_populates="settlements")


class PaymentLedgerEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only immutable payment lifecycle event ledger (zero sensitive credentials)."""

    __tablename__ = "payment_ledger_events"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="non_neg_ledger_amount"),
        Index("ix_payment_ledger_payment_occurred", "payment_id", "occurred_at"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    checkout_session_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("checkout_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    actor_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="SYSTEM", server_default="SYSTEM"
    )
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(192), nullable=False, unique=True, index=True
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class SettlementImportBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Daily PSP settlement report ingestion and reconciliation summary batch."""

    __tablename__ = "settlement_import_batches"
    __table_args__ = (
        CheckConstraint("total_rows >= 0", name="non_neg_settle_rows"),
        CheckConstraint("matched_count >= 0", name="non_neg_settle_matched"),
        CheckConstraint("exception_count >= 0", name="non_neg_settle_exceptions"),
        CheckConstraint(
            "status IN ('COMPLETED', 'COMPLETED_WITH_EXCEPTIONS', 'FAILED')",
            name="valid_settle_batch_status",
        ),
        Index("ix_settlement_batches_provider_date", "provider", "report_date"),
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    report_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    report_date: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="COMPLETED", server_default="COMPLETED", index=True
    )
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    matched_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    exception_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unmatched_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    short_paid_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    overpaid_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    duplicate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_gross_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    total_net_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    exceptions: Mapped[list[SettlementException]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )


class SettlementException(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-row settlement discrepancy (unmatched, short-paid, overpaid, duplicate)."""

    __tablename__ = "settlement_exceptions"
    __table_args__ = (
        CheckConstraint(
            "exception_type IN ('UNMATCHED', 'SHORT_PAID', 'OVERPAID', "
            "'DUPLICATE', 'CURRENCY_MISMATCH')",
            name="valid_settle_exception_type",
        ),
        CheckConstraint(
            "status IN ('OPEN', 'REVIEWED', 'RESOLVED')",
            name="valid_settle_exception_status",
        ),
        Index("ix_settlement_exceptions_batch_type", "batch_id", "exception_type"),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("settlement_import_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    provider_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    provider_refund_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    settlement_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    utr_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    exception_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    expected_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    reported_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    discrepancy_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", server_default="OPEN", index=True
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    batch: Mapped[SettlementImportBatch] = relationship(back_populates="exceptions")
