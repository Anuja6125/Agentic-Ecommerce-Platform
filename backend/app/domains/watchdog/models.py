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
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)


class PriceHistorySnapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Observed product/variant price and stock history captured during watchdog polling."""

    __tablename__ = "price_history_snapshots"
    __table_args__ = (
        CheckConstraint("selling_price >= 0", name="non_neg_hist_selling_price"),
        CheckConstraint("mrp >= 0", name="non_neg_hist_mrp"),
        CheckConstraint("available_quantity >= 0", name="non_neg_hist_avail_qty"),
        Index("ix_price_hist_prod_var_time", "product_id", "product_variant_id", "recorded_at"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    selling_price: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    mrp: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    available_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="WATCHDOG_POLL", server_default="WATCHDOG_POLL"
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class WatchRuleEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only lifecycle, polling, trigger, and guardrail event log for watch rules."""

    __tablename__ = "watch_rule_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('CREATED', 'UPDATED', 'PAUSED', 'RESUMED', 'CANCELLED', 'EXPIRED', "
            "'POLL_CHECKED', 'PRICE_DROP_TRIGGERED', 'RESTOCK_TRIGGERED', 'AUTO_ORDER_BLOCKED', "
            "'POLL_FAILED')",
            name="valid_watch_event_type",
        ),
        Index("ix_watch_events_alert_time", "alert_id", "occurred_at"),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("price_alerts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
    )
    previous_price: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    current_price: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    previous_in_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    current_in_stock: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    trigger_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(192), nullable=True, unique=True, index=True
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class WatchdogPollRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable background watchdog polling run history and crash-recovery audit."""

    __tablename__ = "watchdog_poll_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'FAILED', 'RECOVERED')",
            name="valid_poll_run_status",
        ),
        Index("ix_watchdog_poll_runs_started", "started_at"),
    )

    worker_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    trigger_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="SCHEDULER", server_default="SCHEDULER"
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="RUNNING", server_default="RUNNING", index=True
    )
    rules_claimed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rules_processed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    alerts_triggered: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    errors_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    recovered_stale_locks: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
