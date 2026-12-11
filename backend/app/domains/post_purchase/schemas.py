from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TrackingEventType = Literal[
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
]

ReturnReasonCode = Literal[
    "DAMAGED",
    "DEFECTIVE",
    "WRONG_ITEM",
    "SIZE_ISSUE",
    "NOT_AS_DESCRIBED",
    "OTHER",
]

ReturnType = Literal["RETURN", "EXCHANGE"]

ReversePickupEventType = Literal[
    "RETURN_PICKUP_SCHEDULED",
    "RETURN_IN_TRANSIT",
    "RETURN_RECEIVED",
]

GrievanceCategory = Literal[
    "DELAYED_DELIVERY",
    "DAMAGED_PRODUCT",
    "MISSING_ITEM",
    "INCORRECT_PRODUCT",
    "REFUND_DELAY",
    "SELLER_DISPUTE",
    "OTHER",
]

GrievanceStatus = Literal[
    "OPEN",
    "ACKNOWLEDGED",
    "IN_PROGRESS",
    "RESOLVED",
    "ESCALATED",
    "CLOSED",
]

GrievanceEventDirection = Literal["INBOUND", "OUTBOUND", "INTERNAL"]

RefundWebhookOutcome = Literal["PROCESSING", "SUCCEEDED", "FAILED"]


class OrderSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_number: str
    user_id: uuid.UUID
    status: str
    currency: str
    subtotal_amount: Decimal
    discount_amount: Decimal
    gst_amount: Decimal
    delivery_charge: Decimal
    total_amount: Decimal
    item_count: int
    shipment_count: int
    cancelled_at: datetime | None = None
    delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OrderListResponse(BaseModel):
    total: int
    orders: list[OrderSummaryRead]


class TrackingEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    shipment_id: uuid.UUID | None = None
    event_type: str
    event_source: str
    reference_id: str | None = None
    location: str | None = None
    description: str | None = None
    simulated: bool
    metadata_json: dict[str, Any]
    occurred_at: datetime
    created_at: datetime


class ShipmentTrackingRead(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str | None = None
    tracking_number: str | None = None
    carrier_name: str | None = None
    tracking_url: str | None = None
    status: str
    shipped_at: datetime | None = None
    estimated_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    simulated: bool = True
    disclaimer: str = "Tracking data is locally simulated and not connected to a live carrier."
    events: list[TrackingEventRead] = Field(default_factory=list)


class OrderTrackingResponse(BaseModel):
    order_id: uuid.UUID
    order_number: str
    user_id: uuid.UUID
    order_status: str
    estimated_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None
    simulated: bool = True
    disclaimer: str = (
        "Simulated local tracking adapter active; no live carrier integration is claimed."
    )
    shipments: list[ShipmentTrackingRead]
    timeline: list[TrackingEventRead]


class TrackingEventIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: TrackingEventType
    shipment_id: uuid.UUID | None = None
    event_source: str = Field(default="LOCAL_TRACKING_SIMULATOR", max_length=64)
    reference_id: str | None = Field(default=None, max_length=128)
    location: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    estimated_delivery_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime | None = None


class CancelEligibilityItem(BaseModel):
    order_item_id: uuid.UUID
    product_name: str
    sku: str
    quantity: int
    item_status: str
    eligible: bool
    refundable_amount: Decimal
    reason: str | None = None


class CancellationEligibilityResponse(BaseModel):
    order_id: uuid.UUID
    order_number: str
    order_status: str
    eligible: bool
    reason: str
    cancellable_amount: Decimal
    currency: str = "INR"
    items: list[CancelEligibilityItem]


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=500)
    order_item_ids: list[uuid.UUID] | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    actor_type: Literal["USER", "AGENT", "SYSTEM", "ADMIN"] = "USER"


class CancelOrderResponse(BaseModel):
    order_id: uuid.UUID
    order_number: str
    order_status: str
    cancellation_scope: Literal["FULL", "PARTIAL"]
    cancelled_item_ids: list[uuid.UUID]
    refundable_amount: Decimal
    currency: str = "INR"
    inventory_released_units: int
    payment_refunded: bool = False
    refund_note: str
    cancellation_reference: str
    idempotency_replayed: bool = False


class ReturnEligibilityItem(BaseModel):
    order_item_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    sku: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    eligible: bool
    return_window_days: int
    window_expires_at: datetime | None = None
    reason: str


class ReturnEligibilityResponse(BaseModel):
    order_id: uuid.UUID
    order_number: str
    order_status: str
    eligible: bool
    reason: str
    delivered_at: datetime | None = None
    items: list[ReturnEligibilityItem]


class CreateReturnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_item_id: uuid.UUID | None = None
    quantity: int | None = Field(default=None, ge=1)
    return_type: ReturnType = "RETURN"
    reason_code: ReturnReasonCode
    reason_details: str | None = Field(default=None, max_length=1000)
    evidence_urls: list[str] = Field(default_factory=list, max_length=10)
    evidence_notes: str | None = Field(default=None, max_length=1000)
    replacement_variant_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class ReturnRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    return_number: str
    order_id: uuid.UUID
    order_item_id: uuid.UUID | None = None
    user_id: uuid.UUID
    merchant_id: uuid.UUID
    return_type: str
    quantity: int
    reason_code: str
    reason_details: str | None = None
    status: str
    pickup_tracking_number: str | None = None
    replacement_variant_id: uuid.UUID | None = None
    replacement_order_id: uuid.UUID | None = None
    replacement_note: str | None = None
    refund_amount: Decimal | None = None
    evidence_json: dict[str, Any] = Field(default_factory=dict)
    approved_by: str | None = None
    rejection_reason: str | None = None
    simulated: bool = True
    requested_at: datetime
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ReturnListResponse(BaseModel):
    order_id: uuid.UUID
    returns: list[ReturnRead]


class ReturnDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_id: str = Field(default="ops-reviewer", min_length=2, max_length=128)
    notes: str | None = Field(default=None, max_length=500)


class ReturnPickupEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: ReversePickupEventType
    location: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    reference_id: str | None = Field(default=None, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)


class CreateRefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    amount: Decimal | None = Field(default=None, gt=0)
    reason: str = Field(min_length=3, max_length=500)
    return_id: uuid.UUID | None = None
    cancellation_reference: str | None = Field(default=None, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)
    auto_dispatch_sandbox: bool = False
    simulate_outcome: RefundWebhookOutcome = "SUCCEEDED"

    @field_validator("amount")
    @classmethod
    def quantize_amount(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return value.quantize(Decimal("0.01"))


class RefundApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approver_id: str = Field(min_length=2, max_length=128)
    approved: bool = True
    notes: str | None = Field(default=None, max_length=500)
    auto_dispatch_sandbox: bool = False
    simulate_outcome: RefundWebhookOutcome = "SUCCEEDED"


class RefundWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=4, max_length=128)
    event_type: Literal["refund.processing", "refund.succeeded", "refund.failed"]
    provider_refund_id: str | None = Field(default=None, max_length=128)
    failure_reason: str | None = Field(default=None, max_length=500)
    occurred_at: datetime | None = None


class RefundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    order_id: uuid.UUID
    refund_request_id: uuid.UUID | None = None
    return_id: uuid.UUID | None = None
    cancellation_reference: str | None = None
    provider_refund_id: str | None = None
    idempotency_key: str
    amount: Decimal
    currency: str
    status: str
    reason: str | None = None
    requires_human_approval: bool
    approval_status: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    escalation_reason: str | None = None
    processed_at: datetime | None = None
    simulated: bool = True
    disclaimer: str = (
        "Sandbox refund settlement adapter active; no live bank or UPI payout is performed."
    )
    created_at: datetime
    updated_at: datetime


class RefundWebhookResponse(BaseModel):
    refund: RefundRead
    event_id: str
    signature_verified: bool
    replayed: bool = False


class CreateGrievanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID
    shipment_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    category: GrievanceCategory
    description: str = Field(min_length=5, max_length=2000)
    evidence_urls: list[str] = Field(default_factory=list, max_length=10)
    evidence_notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class GrievanceEventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: GrievanceEventDirection = "INBOUND"
    event_type: str = Field(min_length=2, max_length=64)
    to_status: GrievanceStatus | None = None
    actor_type: Literal["USER", "AGENT", "SYSTEM", "MERCHANT", "ADMIN"] = "MERCHANT"
    actor_id: str | None = Field(default=None, max_length=128)
    summary: str = Field(min_length=3, max_length=1000)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)


class GrievanceEscalateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=1000)
    actor_type: Literal["USER", "AGENT", "SYSTEM", "ADMIN"] = "USER"


class GrievanceResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_summary: str = Field(min_length=3, max_length=1000)
    actor_id: str = Field(default="resolution-desk", min_length=2, max_length=128)
    close_immediately: bool = False


class GrievanceEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    grievance_id: uuid.UUID
    direction: str
    event_type: str
    from_status: str | None = None
    to_status: str | None = None
    actor_type: str
    actor_id: str | None = None
    summary: str
    payload_json: dict[str, Any]
    simulated: bool
    created_at: datetime


class GrievanceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    issue_number: str
    external_igm_id: str | None = None
    user_id: uuid.UUID
    order_id: uuid.UUID
    shipment_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    support_ticket_id: uuid.UUID | None = None
    category: str
    status: str
    description: str
    evidence_json: dict[str, Any]
    seller_reference: str | None = None
    simulated: bool = True
    disclaimer: str = (
        "ONDC IGM-compatible local simulator active; not submitted to a live ONDC network node."
    )
    response_due_at: datetime
    resolution_due_at: datetime
    escalated_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution_summary: str | None = None
    events: list[GrievanceEventRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class GrievanceListResponse(BaseModel):
    total: int
    issues: list[GrievanceRead]


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    channel: str
    notification_type: str
    title: str
    body: str
    status: str
    reference_type: str | None = None
    reference_id: str | None = None
    dedup_key: str | None = None
    simulated: bool
    metadata_json: dict[str, Any]
    sent_at: datetime | None = None
    read_at: datetime | None = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    total: int
    unread_count: int
    notifications: list[NotificationRead]
