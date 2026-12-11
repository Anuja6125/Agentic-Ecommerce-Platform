from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    DEFAULT_CURRENCY,
    EMBEDDING_DIMENSIONS,
    MONEY_TYPE,
    PERCENT_TYPE,
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class ProductCategory(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Hierarchical product category taxonomy."""

    __tablename__ = "product_categories"

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    parent: Mapped[ProductCategory | None] = relationship(
        remote_side="ProductCategory.id", backref="children"
    )
    products: Mapped[list[Product]] = relationship(back_populates="category")


class Product(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Canonical product entity sellable across one or multiple merchants."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("gst_rate_pct >= 0 AND gst_rate_pct <= 28", name="valid_gst_rate"),
        CheckConstraint("average_rating >= 0 AND average_rating <= 5", name="valid_average_rating"),
        CheckConstraint("review_count >= 0", name="non_negative_review_count"),
        Index("ix_products_category_brand", "category_id", "brand"),
        Index("ix_products_name_active", "name", postgresql_where=text("deleted_at IS NULL")),
    )

    category_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("product_categories.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    primary_merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    slug: Mapped[str] = mapped_column(String(180), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    short_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    hsn_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    gst_rate_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("18.00"), server_default="18.00"
    )
    average_rating: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    review_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), nullable=True
    )
    embedding_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    category: Mapped[ProductCategory] = relationship(back_populates="products")
    variants: Mapped[list[ProductVariant]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    images: Mapped[list[ProductImage]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    attributes: Mapped[list[ProductAttribute]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    reviews: Mapped[list[ProductReview]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class ProductVariant(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Specific SKU / variant (size, color, storage, weight) of a canonical product."""

    __tablename__ = "product_variants"
    __table_args__ = (
        CheckConstraint("weight_grams IS NULL OR weight_grams >= 0", name="non_negative_weight"),
        Index("ix_product_variants_product_size_color", "product_id", "size", "color"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sku: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    variant_name: Mapped[str] = mapped_column(String(200), nullable=False)
    size: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    color: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    weight_grams: Mapped[int | None] = mapped_column(Integer, nullable=True)
    barcode: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    attributes_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    product: Mapped[Product] = relationship(back_populates="variants")
    prices: Mapped[list[ProductPrice]] = relationship(
        back_populates="variant", cascade="all, delete-orphan"
    )
    inventory_records: Mapped[list[Inventory]] = relationship(
        back_populates="variant", cascade="all, delete-orphan"
    )


class ProductImage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Product and optional variant media assets."""

    __tablename__ = "product_images"
    __table_args__ = (CheckConstraint("display_order >= 0", name="non_negative_display_order"),)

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
    image_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    alt_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    product: Mapped[Product] = relationship(back_populates="images")


class ProductAttribute(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured technical specifications and filterable facets per product."""

    __tablename__ = "product_attributes"
    __table_args__ = (
        UniqueConstraint("product_id", "attribute_key", name="uq_product_attributes_product_key"),
        Index("ix_product_attributes_key_val", "attribute_key", "attribute_value"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attribute_key: Mapped[str] = mapped_column(String(100), nullable=False)
    attribute_value: Mapped[str] = mapped_column(String(500), nullable=False)
    attribute_group: Mapped[str] = mapped_column(
        String(80), nullable=False, default="General", server_default="General"
    )
    is_filterable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    product: Mapped[Product] = relationship(back_populates="attributes")


class ProductReview(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Verified shopper ratings and reviews."""

    __tablename__ = "product_reviews"
    __table_args__ = (
        CheckConstraint("rating >= 1 AND rating <= 5", name="valid_review_rating"),
        CheckConstraint("helpful_count >= 0", name="non_negative_helpful_count"),
        Index("ix_product_reviews_product_rating", "product_id", "rating"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("merchants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_verified_purchase: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    helpful_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    product: Mapped[Product] = relationship(back_populates="reviews")


class ProductPrice(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Merchant-specific INR pricing offer for a product variant."""

    __tablename__ = "product_prices"
    __table_args__ = (
        UniqueConstraint(
            "product_variant_id",
            "merchant_id",
            name="uq_product_prices_variant_merchant",
        ),
        CheckConstraint("mrp >= 0", name="non_negative_mrp"),
        CheckConstraint("selling_price >= 0", name="non_negative_selling_price"),
        CheckConstraint("mrp >= selling_price", name="mrp_gte_selling_price"),
        CheckConstraint("discount_pct >= 0 AND discount_pct <= 100", name="valid_discount_pct"),
        Index("ix_product_prices_merchant_price", "merchant_id", "selling_price"),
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
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    mrp: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False)
    selling_price: Mapped[Decimal] = mapped_column(MONEY_TYPE, nullable=False, index=True)
    discount_pct: Mapped[Decimal] = mapped_column(
        PERCENT_TYPE, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    gst_inclusive: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    variant: Mapped[ProductVariant] = relationship(back_populates="prices")


class Inventory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Real-time merchant stock and reservation tracking per variant."""

    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint(
            "product_variant_id",
            "merchant_id",
            name="uq_inventory_variant_merchant",
        ),
        CheckConstraint("stock_quantity >= 0", name="non_negative_stock"),
        CheckConstraint("reserved_quantity >= 0", name="non_negative_reserved"),
        CheckConstraint("reserved_quantity <= stock_quantity", name="reserved_lte_stock"),
        CheckConstraint("reorder_level >= 0", name="non_negative_reorder_level"),
        Index("ix_inventory_merchant_stock", "merchant_id", "stock_quantity"),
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
    stock_quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    reserved_quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    reorder_level: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    warehouse_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    warehouse_pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    variant: Mapped[ProductVariant] = relationship(back_populates="inventory_records")

    @property
    def available_quantity(self) -> int:
        return max(self.stock_quantity - self.reserved_quantity, 0)
