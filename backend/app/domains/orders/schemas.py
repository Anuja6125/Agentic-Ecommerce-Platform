from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    merchant_id: uuid.UUID
    product_id: uuid.UUID
    product_variant_id: uuid.UUID
    merchant_external_order_id: str | None
    product_name_snapshot: str
    sku_snapshot: str
    quantity: int
    unit_price: Decimal
    gst_rate_pct: Decimal
    gst_amount: Decimal
    discount_amount: Decimal
    line_total: Decimal
    currency: str
    item_status: str
    created_at: datetime


class OrderStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_status: str | None
    to_status: str
    changed_by_type: str
    changed_by_id: str | None
    reason: str | None
    created_at: datetime


class ShipmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    merchant_id: uuid.UUID
    tracking_number: str | None
    carrier_name: str | None
    tracking_url: str | None
    status: str
    shipped_at: datetime | None
    estimated_delivery_at: datetime | None
    delivered_at: datetime | None


class ReturnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    return_number: str
    order_item_id: uuid.UUID | None
    merchant_id: uuid.UUID
    reason_code: str
    reason_details: str | None
    status: str
    requested_at: datetime
    resolved_at: datetime | None


class RefundRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    return_id: uuid.UUID | None
    amount: Decimal
    currency: str
    reason: str
    status: str
    processed_at: datetime | None
    created_at: datetime


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_number: str
    user_id: uuid.UUID
    cart_id: uuid.UUID | None
    shipping_address_id: uuid.UUID | None
    shipping_address_snapshot: dict[str, Any]
    status: str
    currency: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    gst_amount: Decimal
    delivery_charge: Decimal
    total_amount: Decimal
    idempotency_key: str | None
    notes: str | None
    cancelled_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemResponse] = Field(default_factory=list)
    status_history: list[OrderStatusHistoryResponse] = Field(default_factory=list)
    shipments: list[ShipmentResponse] = Field(default_factory=list)
    returns: list[ReturnResponse] = Field(default_factory=list)
    refund_requests: list[RefundRequestResponse] = Field(default_factory=list)
