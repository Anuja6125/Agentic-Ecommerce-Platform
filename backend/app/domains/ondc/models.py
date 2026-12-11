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

ONDC_LIFECYCLE_STATES = (
    "SEARCH_SENT",
    "SEARCH_RECEIVED",
    "SELECT_SENT",
    "SELECT_RECEIVED",
    "INIT_SENT",
    "INIT_RECEIVED",
    "CONFIRM_SENT",
    "CONFIRM_RECEIVED",
    "STATUS_CHECKED",
    "UPDATE_SENT",
    "CANCELLED",
    "FAILED",
    "PARTIALLY_FAILED",
)
_ONDC_STATE_SQL = ", ".join(f"'{s}'" for s in ONDC_LIFECYCLE_STATES)

BECKN_ACTIONS = (
    "search",
    "on_search",
    "select",
    "on_select",
    "init",
    "on_init",
    "confirm",
    "on_confirm",
    "status",
    "on_status",
    "cancel",
    "on_cancel",
    "update",
    "on_update",
)
_BECKN_ACTION_SQL = ", ".join(f"'{a}'" for a in BECKN_ACTIONS)


class OndcTransaction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent ONDC Beckn Buyer App transaction tracking lifecycle, offers, and order links."""

    __tablename__ = "ondc_transactions"
    __table_args__ = (
        CheckConstraint(f"lifecycle_state IN ({_ONDC_STATE_SQL})", name="valid_ondc_state"),
        CheckConstraint(
            "environment IN ('simulator', 'sandbox', 'production')",
            name="valid_ondc_env",
        ),
        CheckConstraint(
            "quoted_total_inr IS NULL OR quoted_total_inr >= 0",
            name="non_neg_ondc_quote",
        ),
        Index("ix_ondc_tx_user_created", "user_id", "created_at"),
    )

    transaction_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    environment: Mapped[str] = mapped_column(
        String(24), nullable=False, default="simulator", server_default="simulator"
    )
    domain: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ONDC:RET10", server_default="ONDC:RET10"
    )
    protocol_version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="1.2.0", server_default="1.2.0"
    )
    city: Mapped[str] = mapped_column(
        String(32), nullable=False, default="std:080", server_default="std:080"
    )
    lifecycle_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="SEARCH_SENT", server_default="SEARCH_SENT", index=True
    )
    selected_bpp_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    selected_bpp_uri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    selected_provider_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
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
    quoted_total_inr: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    offers_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    selected_quote_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    seller_orders_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class OndcProtocolMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable audit log of signed outbound Beckn requests and callbacks (PII-redacted)."""

    __tablename__ = "ondc_protocol_messages"
    __table_args__ = (
        CheckConstraint(f"action IN ({_BECKN_ACTION_SQL})", name="valid_beckn_action"),
        CheckConstraint(
            "direction IN ('OUTBOUND', 'INBOUND_CALLBACK')",
            name="valid_ondc_direction",
        ),
        CheckConstraint(
            "ack_status IN ('ACK', 'NACK', 'TIMEOUT', 'ERROR')",
            name="valid_ondc_ack_status",
        ),
        Index("ix_ondc_msg_tx_action", "transaction_id", "action", "occurred_at"),
    )

    transaction_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("ondc_transactions.transaction_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    message_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(24), nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    bpp_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ack_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ACK", server_default="ACK"
    )
    signature_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(
        String(192), nullable=False, unique=True, index=True
    )
    payload_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )


class OndcDeadLetter(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Dead-letter queue for failed ONDC callbacks, invalid signatures, and seller timeouts."""

    __tablename__ = "ondc_dead_letters"
    __table_args__ = (Index("ix_ondc_dlq_tx_resolved", "transaction_id", "resolved"),)

    transaction_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    bpp_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    error_detail: Mapped[str] = mapped_column(Text, nullable=False)
    retry_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    resolved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
