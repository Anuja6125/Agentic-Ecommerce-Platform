from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    utc_now,
)

TRACKING_EVENT_TYPES = (
    "ORDER_CONFIRMED",
    "PROCESSING",
    "PACKED",
    "DISPATCHED",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "DELIVERY_FAILED",
    "CANCELLED",
    "RETURN_REQUESTED",
    "RETURN_PICKUP_SCHEDULED",
    "RETURN_IN_TRANSIT",
    "RETURN_RECEIVED",
    "REFUND_INITIATED",
    "REFUNDED",
)
_TRACKING_EVENT_SQL = ", ".join(f"'{e}'" for e in TRACKING_EVENT_TYPES)

GRIEVANCE_CATEGORIES = (
    "DELAYED_DELIVERY",
    "DAMAGED_PRODUCT",
    "MISSING_ITEM",
    "INCORRECT_PRODUCT",
    "REFUND_DELAY",
    "SELLER_DISPUTE",
    "OTHER",
)
_GRIEVANCE_CAT_SQL = ", ".join(f"'{c}'" for c in GRIEVANCE_CATEGORIES)

GRIEVANCE_STATUSES = (
    "OPEN",
    "ACKNOWLEDGED",
    "IN_PROGRESS",
    "RESOLVED",
    "ESCALATED",
    "CLOSED",
)
_GRIEVANCE_STATUS_SQL = ", ".join(f"'{s}'" for s in GRIEVANCE_STATUSES)


class OrderTrackingEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only granular order & shipment tracking timeline event."""

    __tablename__ = "order_tracking_events"
    __table_args__ = (
        CheckConstraint(f"event_type IN ({_TRACKING_EVENT_SQL})", name="valid_tracking_event_type"),
        Index("ix_order_tracking_events_order_occurred", "order_id", "occurred_at"),
        Index("ix_order_tracking_events_shipment_occurred", "shipment_id", "occurred_at"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shipments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    event_source: Mapped[str] = mapped_column(
        String(64), nullable=False, default="LOCAL_TRACKING_SIMULATOR"
    )
    reference_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class GrievanceCase(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """ONDC IGM-compatible grievance case linked to orders, shipments, and support tickets."""

    __tablename__ = "grievance_cases"
    __table_args__ = (
        CheckConstraint(f"category IN ({_GRIEVANCE_CAT_SQL})", name="valid_grievance_category"),
        CheckConstraint(f"status IN ({_GRIEVANCE_STATUS_SQL})", name="valid_grievance_status"),
        Index("ix_grievance_cases_user_status", "user_id", "status"),
        Index("ix_grievance_cases_order_status", "order_id", "status"),
    )

    issue_number: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    external_igm_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("shipments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    support_ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", server_default="OPEN", index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    seller_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    response_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolution_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    events: Mapped[list[GrievanceEvent]] = relationship(
        back_populates="grievance", cascade="all, delete-orphan"
    )


class GrievanceEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only inbound/outbound ONDC IGM grievance audit event."""

    __tablename__ = "grievance_events"
    __table_args__ = (
        CheckConstraint(
            "direction IN ('INBOUND', 'OUTBOUND', 'INTERNAL')",
            name="valid_grievance_direction",
        ),
        Index("ix_grievance_events_grievance_created", "grievance_id", "created_at"),
    )

    grievance_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("grievance_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False, default="OUTBOUND")
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="SYSTEM")
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    grievance: Mapped[GrievanceCase] = relationship(back_populates="events")
