from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProductPriceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: uuid.UUID
    currency: Literal["INR"] = "INR"
    mrp: Decimal = Field(..., ge=Decimal("0.00"))
    selling_price: Decimal = Field(..., ge=Decimal("0.00"))
    gst_inclusive: bool = True

    @model_validator(mode="after")
    def validate_price_bounds(self) -> ProductPriceInput:
        if self.mrp < self.selling_price:
            raise ValueError("mrp must be greater than or equal to selling_price")
        return self


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: uuid.UUID
    stock_quantity: int = Field(..., ge=0)
    reserved_quantity: int = Field(default=0, ge=0)
    reorder_level: int = Field(default=5, ge=0)
    warehouse_code: str | None = Field(default=None, max_length=64)
    warehouse_pincode: str | None = Field(default=None, max_length=12)

    @model_validator(mode="after")
    def validate_reservation(self) -> InventoryInput:
        if self.reserved_quantity > self.stock_quantity:
            raise ValueError("reserved_quantity cannot exceed stock_quantity")
        return self


class ProductVariantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(..., min_length=2, max_length=100)
    variant_name: str = Field(..., min_length=1, max_length=200)
    size: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=50)
    weight_grams: int | None = Field(default=None, ge=0)
    barcode: str | None = Field(default=None, max_length=64)
    attributes_json: dict[str, Any] = Field(default_factory=dict)
    prices: list[ProductPriceInput] = Field(default_factory=list)
    inventory: list[InventoryInput] = Field(default_factory=list)


class ProductImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_url: str = Field(..., min_length=5, max_length=1024)
    alt_text: str | None = Field(default=None, max_length=255)
    display_order: int = Field(default=0, ge=0)
    is_primary: bool = False


class ProductAttributeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute_key: str = Field(..., min_length=1, max_length=100)
    attribute_value: str = Field(..., min_length=1, max_length=500)
    attribute_group: str = Field(default="General", max_length=80)
    is_filterable: bool = True


class ProductCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID
    primary_merchant_id: uuid.UUID | None = None
    slug: str = Field(..., min_length=2, max_length=180, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(..., min_length=2, max_length=255)
    brand: str = Field(..., min_length=1, max_length=120)
    short_description: str | None = Field(default=None, max_length=500)
    description: str = Field(..., min_length=5)
    hsn_code: str | None = Field(default=None, max_length=16)
    gst_rate_pct: Decimal = Field(default=Decimal("18.00"), ge=Decimal("0"), le=Decimal("28"))
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    variants: list[ProductVariantInput] = Field(default_factory=list)
    images: list[ProductImageInput] = Field(default_factory=list)
    attributes: list[ProductAttributeInput] = Field(default_factory=list)


class ProductCategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    slug: str
    description: str | None


class ProductPriceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_variant_id: uuid.UUID
    merchant_id: uuid.UUID
    currency: str
    mrp: Decimal
    selling_price: Decimal
    discount_pct: Decimal
    gst_inclusive: bool
    is_active: bool


class InventoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_variant_id: uuid.UUID
    merchant_id: uuid.UUID
    stock_quantity: int
    reserved_quantity: int
    available_quantity: int
    reorder_level: int
    warehouse_code: str | None
    warehouse_pincode: str | None


class ProductVariantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    sku: str
    variant_name: str
    size: str | None
    color: str | None
    weight_grams: int | None
    barcode: str | None
    attributes_json: dict[str, Any]
    is_active: bool
    prices: list[ProductPriceResponse] = Field(default_factory=list)
    inventory_records: list[InventoryResponse] = Field(default_factory=list)


class ProductImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    image_url: str
    alt_text: str | None
    display_order: int
    is_primary: bool


class ProductAttributeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    attribute_key: str
    attribute_value: str
    attribute_group: str
    is_filterable: bool


class ProductReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    merchant_id: uuid.UUID | None
    rating: int
    title: str | None
    comment: str | None
    is_verified_purchase: bool
    helpful_count: int
    created_at: datetime


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category_id: uuid.UUID
    primary_merchant_id: uuid.UUID | None
    slug: str
    name: str
    brand: str
    short_description: str | None
    description: str
    hsn_code: str | None
    gst_rate_pct: Decimal
    average_rating: Decimal
    review_count: int
    is_active: bool
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    category: ProductCategoryResponse | None = None
    variants: list[ProductVariantResponse] = Field(default_factory=list)
    images: list[ProductImageResponse] = Field(default_factory=list)
    attributes: list[ProductAttributeResponse] = Field(default_factory=list)
    reviews: list[ProductReviewResponse] = Field(default_factory=list)
