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
    UniqueConstraint,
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
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)

MERCHANT_INTEGRATION_TYPES = (
    "ONDC",
    "SHOPIFY",
    "WOOCOMMERCE",
    "DIRECT_D2C",
    "DEMO_MERCHANT",
)


class Merchant(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Seller / merchant organization participating in the agentic commerce network."""

    __tablename__ = "merchants"
    __table_args__ = (
        CheckConstraint(
            "integration_type IN ('ONDC', 'SHOPIFY', 'WOOCOMMERCE', 'DIRECT_D2C', 'DEMO_MERCHANT')",
            name="valid_integration_type",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'SUSPENDED', 'INACTIVE')",
            name="valid_status",
        ),
        CheckConstraint("rating >= 0 AND rating <= 5", name="valid_rating_range"),
        Index(
            "ix_merchants_active_integration",
            "integration_type",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    integration_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    gstin: Mapped[str | None] = mapped_column(String(20), nullable=True, unique=True)
    support_email: Mapped[str] = mapped_column(String(255), nullable=False)
    support_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    rating: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, default=Decimal("4.50"), server_default="4.50"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ACTIVE", server_default="ACTIVE", index=True
    )
    is_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    integrations: Mapped[list[MerchantIntegration]] = relationship(
        back_populates="merchant", cascade="all, delete-orphan"
    )
    settings: Mapped[MerchantSetting | None] = relationship(
        back_populates="merchant", uselist=False, cascade="all, delete-orphan"
    )


class MerchantIntegration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Technical connector configuration for ONDC, Shopify, WooCommerce, D2C, or Demo."""

    __tablename__ = "merchant_integrations"
    __table_args__ = (
        UniqueConstraint(
            "merchant_id",
            "integration_type",
            name="uq_merchant_integrations_merchant_type",
        ),
        CheckConstraint(
            "integration_type IN ('ONDC', 'SHOPIFY', 'WOOCOMMERCE', 'DIRECT_D2C', 'DEMO_MERCHANT')",
            name="valid_integration_type",
        ),
        CheckConstraint(
            "status IN ('UNCONFIGURED', 'CONFIGURED', 'ACTIVE', 'ERROR', 'DISABLED')",
            name="valid_status",
        ),
        CheckConstraint(
            "auth_scheme IN ('API_KEY', 'OAUTH2', 'BECKN_SIGNATURE', 'NONE')",
            name="valid_auth_scheme",
        ),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    integration_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_merchant_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    mcp_endpoint_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    webhook_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    auth_scheme: Mapped[str] = mapped_column(
        String(32), nullable=False, default="API_KEY", server_default="API_KEY"
    )
    credentials_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="CONFIGURED", server_default="CONFIGURED"
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    merchant: Mapped[Merchant] = relationship(back_populates="integrations")


class MerchantSetting(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Operational commerce policies and INR settlement parameters per merchant."""

    __tablename__ = "merchant_settings"
    __table_args__ = (
        CheckConstraint(
            "default_gst_rate_pct >= 0 AND default_gst_rate_pct <= 28", name="valid_gst"
        ),
        CheckConstraint("free_delivery_threshold_inr >= 0", name="non_neg_free_del"),
        CheckConstraint("standard_delivery_charge_inr >= 0", name="non_neg_del_charge"),
        CheckConstraint("return_window_days >= 0", name="non_neg_return_days"),
        CheckConstraint("settlement_cycle_days >= 0", name="non_neg_settlement_days"),
        CheckConstraint(
            "platform_commission_pct >= 0 AND platform_commission_pct <= 100",
            name="valid_commission_pct",
        ),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    default_currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    default_gst_rate_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("18.00"), server_default="18.00"
    )
    free_delivery_threshold_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("499.00"), server_default="499.00"
    )
    standard_delivery_charge_inr: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("49.00"), server_default="49.00"
    )
    return_window_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default="7"
    )
    settlement_cycle_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2, server_default="2"
    )
    platform_commission_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("5.00"), server_default="5.00"
    )
    supports_cod: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    supports_upi: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    auto_accept_orders: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    serviceable_pincodes_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    merchant: Mapped[Merchant] = relationship(back_populates="settings")
