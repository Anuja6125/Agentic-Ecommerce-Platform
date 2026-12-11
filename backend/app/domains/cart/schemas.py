from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CartCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: str | None = Field(default=None, max_length=128)
    currency: Literal["INR"] = "INR"


class CartItemAddRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    merchant_id: uuid.UUID
    product_variant_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=50)
    cart_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class CartItemUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    quantity: int = Field(..., ge=1, le=50)
    expected_cart_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class CartCouponOptimizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coupon_codes: list[str] = Field(default_factory=list, max_length=16)
    auto_optimize: bool = True


class CartCouponApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coupon_codes: list[str] = Field(default_factory=list, max_length=16)
    auto_optimize: bool = False
    expected_cart_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class CartRefreshPricesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_cart_version: int | None = Field(default=None, ge=1)


class AppliedCouponResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    cart_id: uuid.UUID
    coupon_id: uuid.UUID | None
    merchant_id: uuid.UUID | None
    coupon_code: str
    discount_type: str
    discount_amount: Decimal
    currency: str
    applied_at: datetime


class CartItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    cart_id: uuid.UUID
    merchant_id: uuid.UUID
    product_id: uuid.UUID
    product_variant_id: uuid.UUID
    quantity: int
    unit_price_snapshot: Decimal
    mrp_snapshot: Decimal
    gst_rate_pct: Decimal
    gst_amount: Decimal
    delivery_charge: Decimal
    line_total: Decimal
    currency: str
    product_name_snapshot: str
    sku_snapshot: str
    created_at: datetime
    updated_at: datetime


class CartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    session_id: str | None
    status: str
    currency: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    gst_amount: Decimal
    delivery_charge: Decimal
    total_amount: Decimal
    version: int
    merchant_count: int = 0
    created_at: datetime
    updated_at: datetime
    items: list[CartItemResponse] = Field(default_factory=list)
    applied_coupons: list[AppliedCouponResponse] = Field(default_factory=list)
