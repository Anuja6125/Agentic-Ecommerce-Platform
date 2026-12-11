from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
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
)

CHECKOUT_STATUSES = (
    "DRAFT",
    "VALIDATED",
    "AWAITING_CONFIRMATION",
    "CONFIRMED",
    "PAYMENT_PENDING",
    "PAID",
    "FAILED",
    "CANCELLED",
    "EXPIRED",
)
_CHECKOUT_STATUS_SQL = ", ".join(f"'{s}'" for s in CHECKOUT_STATUSES)

RESERVATION_STATUSES = ("ACTIVE", "COMMITTED", "RELEASED", "EXPIRED")
_RESERVATION_STATUS_SQL = ", ".join(f"'{s}'" for s in RESERVATION_STATUSES)


class CheckoutSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable deterministic checkout snapshot with expiry and explicit confirmation."""

    __tablename__ = "checkout_sessions"
    __table_args__ = (
        CheckConstraint(f"status IN ({_CHECKOUT_STATUS_SQL})", name="valid_checkout_status"),
        CheckConstraint("cart_version >= 1", name="positive_cart_version"),
        CheckConstraint("subtotal_amount >= 0", name="non_neg_subtotal"),
        CheckConstraint("discount_amount >= 0", name="non_neg_discount"),
        CheckConstraint("gst_amount >= 0", name="non_neg_gst"),
        CheckConstraint("delivery_charge >= 0", name="non_neg_delivery"),
        CheckConstraint("total_amount >= 0", name="non_neg_total"),
        Index("ix_checkout_sessions_user_status", "user_id", "status"),
        Index("ix_checkout_sessions_expires_at", "expires_at"),
    )

    checkout_number: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cart_version: Mapped[int] = mapped_column(Integer, nullable=False)
    shipping_address_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("user_addresses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="DRAFT", server_default="DRAFT", index=True
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    subtotal_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    gst_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    delivery_charge: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    total_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    coupon_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    validation_warnings_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    confirm_idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    confirmation_actor: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        index=True,
    )
    payment_reference: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    payment_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    reservations: Mapped[list[InventoryReservation]] = relationship(
        back_populates="checkout_session", cascade="all, delete-orphan"
    )
    state_events: Mapped[list[CheckoutStateEvent]] = relationship(
        back_populates="checkout_session", cascade="all, delete-orphan"
    )


class InventoryReservation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Time-bounded inventory hold tied to a checkout session to prevent overselling."""

    __tablename__ = "inventory_reservations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="positive_reservation_quantity"),
        CheckConstraint(f"status IN ({_RESERVATION_STATUS_SQL})", name="valid_reservation_status"),
        Index("ix_inventory_reservations_inv_status", "inventory_id", "status"),
        Index("ix_inventory_reservations_expires_at", "expires_at"),
    )

    checkout_session_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("checkout_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    inventory_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("inventory.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="ACTIVE", server_default="ACTIVE", index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    checkout_session: Mapped[CheckoutSession] = relationship(back_populates="reservations")


class CheckoutStateEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only audit trail for every checkout state machine transition."""

    __tablename__ = "checkout_state_events"
    __table_args__ = (
        CheckConstraint(
            f"from_status IS NULL OR from_status IN ({_CHECKOUT_STATUS_SQL})",
            name="valid_checkout_from_status",
        ),
        CheckConstraint(f"to_status IN ({_CHECKOUT_STATUS_SQL})", name="valid_checkout_to_status"),
        CheckConstraint(
            "actor_type IN ('USER', 'SYSTEM', 'PAYMENT_WEBHOOK', 'AGENT')",
            name="valid_checkout_actor_type",
        ),
        Index("ix_checkout_state_events_session_created", "checkout_session_id", "created_at"),
    )

    checkout_session_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("checkout_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    checkout_session: Mapped[CheckoutSession] = relationship(back_populates="state_events")
