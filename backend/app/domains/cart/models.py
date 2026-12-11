from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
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


class Coupon(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Reusable promotional coupon definitions (platform-wide or merchant-scoped)."""

    __tablename__ = "coupons"
    __table_args__ = (
        CheckConstraint("discount_type IN ('PERCENTAGE', 'FLAT')", name="valid_discount_type"),
        CheckConstraint("discount_value > 0", name="positive_discount_value"),
        CheckConstraint(
            "max_discount_amount IS NULL OR max_discount_amount >= 0",
            name="non_neg_max_discount",
        ),
        CheckConstraint("min_order_amount >= 0", name="non_neg_min_order"),
        CheckConstraint("usage_limit IS NULL OR usage_limit > 0", name="positive_usage_limit"),
        CheckConstraint("used_count >= 0", name="non_neg_used_count"),
        CheckConstraint("scope IN ('CART', 'MERCHANT', 'PRODUCT')", name="valid_coupon_scope"),
        CheckConstraint(
            "per_user_limit IS NULL OR per_user_limit > 0",
            name="positive_per_user_limit",
        ),
        CheckConstraint(
            "funding_source IN ('PLATFORM', 'MERCHANT', 'SHARED')",
            name="valid_funding_source",
        ),
        CheckConstraint(
            "merchant_funding_pct >= 0 AND merchant_funding_pct <= 100",
            name="valid_merchant_funding_pct",
        ),
    )

    code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    scope: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CART", server_default="CART", index=True
    )
    category_slug: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    discount_type: Mapped[str] = mapped_column(String(20), nullable=False)
    discount_value: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    max_discount_amount: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    min_order_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    usage_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    per_user_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    funding_source: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PLATFORM", server_default="PLATFORM"
    )
    merchant_funding_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    is_stackable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    stack_group: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class Cart(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Universal multi-merchant shopping cart per shopper."""

    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE', 'CHECKOUT_IN_PROGRESS', 'CONVERTED', 'ABANDONED', 'EXPIRED')",
            name="valid_cart_status",
        ),
        CheckConstraint("subtotal_amount >= 0", name="non_neg_subtotal"),
        CheckConstraint("discount_amount >= 0", name="non_neg_discount"),
        CheckConstraint("gst_amount >= 0", name="non_neg_gst"),
        CheckConstraint("delivery_charge >= 0", name="non_neg_delivery"),
        CheckConstraint("total_amount >= 0", name="non_neg_total"),
        CheckConstraint("version >= 1", name="positive_version"),
        Index(
            "uq_carts_one_active_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ACTIVE", server_default="ACTIVE", index=True
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    subtotal_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    discount_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    gst_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    delivery_charge: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    total_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list[CartItem]] = relationship(
        back_populates="cart", cascade="all, delete-orphan"
    )
    applied_coupons: Mapped[list[AppliedCoupon]] = relationship(
        back_populates="cart", cascade="all, delete-orphan"
    )


class CartItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Line item in a universal cart with merchant attribution and price snapshot."""

    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint(
            "cart_id",
            "product_variant_id",
            "merchant_id",
            name="uq_cart_items_cart_variant_merchant",
        ),
        CheckConstraint("quantity > 0 AND quantity <= 50", name="valid_quantity_range"),
        CheckConstraint("unit_price_snapshot >= 0", name="non_neg_unit_price"),
        CheckConstraint("mrp_snapshot >= unit_price_snapshot", name="mrp_gte_unit_price"),
        CheckConstraint("gst_rate_pct >= 0 AND gst_rate_pct <= 28", name="valid_gst_rate"),
        CheckConstraint("gst_amount >= 0", name="non_neg_gst_amount"),
        CheckConstraint("delivery_charge >= 0", name="non_neg_delivery_charge"),
        CheckConstraint("line_total >= 0", name="non_neg_line_total"),
        Index("ix_cart_items_cart_merchant", "cart_id", "merchant_id"),
    )

    cart_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_price_snapshot: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    mrp_snapshot: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    gst_rate_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("18.00"), server_default="18.00"
    )
    gst_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    delivery_charge: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    line_total: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    product_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    sku_snapshot: Mapped[str] = mapped_column(String(100), nullable=False)

    cart: Mapped[Cart] = relationship(back_populates="items")


class AppliedCoupon(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Promotional coupons currently applied to a universal cart."""

    __tablename__ = "applied_coupons"
    __table_args__ = (
        UniqueConstraint("cart_id", "coupon_code", name="uq_applied_coupons_cart_code"),
        CheckConstraint("discount_type IN ('PERCENTAGE', 'FLAT')", name="valid_discount_type"),
        CheckConstraint("discount_amount >= 0", name="non_neg_discount_amount"),
    )

    cart_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    coupon_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("coupons.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    coupon_code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    discount_type: Mapped[str] = mapped_column(String(20), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    cart: Mapped[Cart] = relationship(back_populates="applied_coupons")


class CouponRedemption(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Auditable per-user, per-order coupon redemption ledger preventing concurrent overuse."""

    __tablename__ = "coupon_redemptions"
    __table_args__ = (
        UniqueConstraint("coupon_id", "order_id", name="uq_coupon_redemptions_coupon_order"),
        CheckConstraint("discount_amount >= 0", name="non_neg_redemption_discount"),
        CheckConstraint("platform_funded_amount >= 0", name="non_neg_platform_funded"),
        CheckConstraint("merchant_funded_amount >= 0", name="non_neg_merchant_funded"),
        Index("ix_coupon_redemptions_coupon_user", "coupon_id", "user_id"),
    )

    coupon_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("coupons.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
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
    checkout_session_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("checkout_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    coupon_code: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    discount_amount: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    platform_funded_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    merchant_funded_amount: Mapped[Decimal] = mapped_column(
        MONEY_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    redeemed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class CartMutationIdempotency(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Idempotency ledger for repeated universal cart add/update/remove/coupon mutations."""

    __tablename__ = "cart_mutation_idempotency"
    __table_args__ = (Index("ix_cart_mut_idem_user_cart", "user_id", "cart_id"),)

    idempotency_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    result_cart_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
