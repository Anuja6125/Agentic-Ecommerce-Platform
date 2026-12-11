from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.guardrail_cart_ledger.coupon_optimizer import CouponOptimizationResult

PaymentMethodType = Literal["UPI", "CARD", "NETBANKING", "WALLET", "COD"]
SimulatedPaymentOutcome = Literal["PENDING", "SUCCESS", "FAILED"]


class CheckoutValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    cart_id: uuid.UUID | None = None
    coupon_code: str | None = Field(default=None, max_length=50)
    coupon_codes: list[str] | None = Field(default=None, max_length=16)
    auto_optimize_coupons: bool = False
    strict_price_lock: bool = False
    shipping_address_id: uuid.UUID | None = None


class CheckoutCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    cart_id: uuid.UUID | None = None
    coupon_code: str | None = Field(default=None, max_length=50)
    coupon_codes: list[str] | None = Field(default=None, max_length=16)
    auto_optimize_coupons: bool = False
    strict_price_lock: bool = False
    shipping_address_id: uuid.UUID | None = None
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    snapshot_ttl_seconds: int | None = Field(default=None, ge=5, le=7200)


class CheckoutConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    explicit_user_confirmation: bool
    confirmation_actor: Literal["USER", "AGENT", "LLM", "SYSTEM"] = "USER"
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    payment_method: PaymentMethodType = "UPI"
    upi_vpa_masked: str | None = Field(default=None, max_length=128)
    simulated_outcome: SimulatedPaymentOutcome = "SUCCESS"
    simulate_failed_merchant_id: uuid.UUID | None = None


class CheckoutCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    reason: str = Field(default="Cancelled by shopper", min_length=2, max_length=500)
    idempotency_key: str = Field(..., min_length=6, max_length=128)


class ValidationIssue(BaseModel):
    code: str
    severity: Literal["ERROR", "WARNING"]
    message: str
    item_id: uuid.UUID | None = None
    sku: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ValidatedCheckoutItem(BaseModel):
    cart_item_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str
    product_id: uuid.UUID
    product_variant_id: uuid.UUID
    product_name: str
    variant_name: str
    sku: str
    quantity: int
    cart_snapshot_price_inr: Decimal
    live_unit_price_inr: Decimal
    live_mrp_inr: Decimal
    price_changed: bool
    gst_rate_pct: Decimal
    gst_inclusive: bool
    taxable_amount_inr: Decimal
    gst_amount_inr: Decimal
    cgst_amount_inr: Decimal = Decimal("0.00")
    sgst_amount_inr: Decimal = Decimal("0.00")
    line_total_inr: Decimal
    available_stock: int
    in_stock: bool = True
    category_slug: str | None = None
    currency: str = "INR"


class MerchantCheckoutGroup(BaseModel):
    merchant_id: uuid.UUID
    merchant_code: str
    merchant_name: str
    integration_type: str
    estimated_delivery_days: str
    is_delivery_estimate: bool = True
    return_window_days: int = 7
    free_delivery_threshold_inr: Decimal
    amount_to_free_delivery_inr: Decimal = Decimal("0.00")
    subtotal_inr: Decimal
    taxable_amount_inr: Decimal = Decimal("0.00")
    gst_amount_inr: Decimal
    cgst_amount_inr: Decimal = Decimal("0.00")
    sgst_amount_inr: Decimal = Decimal("0.00")
    delivery_charge_inr: Decimal
    discount_inr: Decimal = Decimal("0.00")
    platform_funded_discount_inr: Decimal = Decimal("0.00")
    merchant_funded_discount_inr: Decimal = Decimal("0.00")
    payable_inr: Decimal = Decimal("0.00")
    applied_coupon_codes: list[str] = Field(default_factory=list)
    items: list[ValidatedCheckoutItem]


class CheckoutTotalsBreakdown(BaseModel):
    currency: str = "INR"
    subtotal_inr: Decimal
    discount_inr: Decimal
    platform_funded_discount_inr: Decimal = Decimal("0.00")
    merchant_funded_discount_inr: Decimal = Decimal("0.00")
    taxable_amount_inr: Decimal
    gst_amount_inr: Decimal
    cgst_amount_inr: Decimal = Decimal("0.00")
    sgst_amount_inr: Decimal = Decimal("0.00")
    delivery_charge_inr: Decimal
    payable_total_inr: Decimal
    applied_coupon_code: str | None = None
    applied_coupon_codes: list[str] = Field(default_factory=list)
    merchant_count: int
    item_count: int


class CheckoutValidationResponse(BaseModel):
    valid: bool
    cart_id: uuid.UUID
    cart_version: int
    user_id: uuid.UUID
    shipping_address_snapshot: dict[str, Any] = Field(default_factory=dict)
    merchant_groups: list[MerchantCheckoutGroup]
    totals: CheckoutTotalsBreakdown
    coupon_optimization: CouponOptimizationResult | None = None
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)
    price_changes_detected: bool = False


class MerchantFulfillmentGroupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fulfillment_number: str
    order_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str | None = None
    shipment_id: uuid.UUID | None = None
    status: str
    currency: str = "INR"
    subtotal_amount: Decimal
    discount_amount: Decimal
    gst_amount: Decimal
    shipping_amount: Decimal
    payable_amount: Decimal
    platform_funded_discount: Decimal
    merchant_funded_discount: Decimal
    estimated_delivery_label: str | None = None
    return_window_days: int
    failure_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class ReservationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_variant_id: uuid.UUID
    merchant_id: uuid.UUID
    quantity: int
    status: str
    expires_at: datetime


class CheckoutStateEventItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_status: str | None
    to_status: str
    actor_type: str
    actor_id: str | None
    reason: str | None
    created_at: datetime


class SandboxPaymentSummary(BaseModel):
    sandbox_mode: Literal[True] = True
    disclaimer: str = (
        "LOCAL PAYMENT SANDBOX — SIMULATED ONLY. Not connected to live UPI, Razorpay, "
        "Cashfree, or NPCI."
    )
    payment_id: uuid.UUID
    payment_reference: str
    provider: str
    payment_method: str
    status: str
    amount_inr: Decimal
    currency: str = "INR"
    upi_vpa_masked: str | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    checkout_session_id: uuid.UUID | None = None
    checkout_status: str | None = None
    captured_at: datetime | None = None
    failure_reason: str | None = None


class CheckoutSessionResponse(BaseModel):
    checkout_id: uuid.UUID
    checkout_number: str
    user_id: uuid.UUID
    cart_id: uuid.UUID
    cart_version: int
    status: str
    currency: str = "INR"
    subtotal_amount: Decimal
    discount_amount: Decimal
    gst_amount: Decimal
    delivery_charge: Decimal
    total_amount: Decimal
    coupon_code: str | None = None
    snapshot: dict[str, Any]
    validation_warnings: list[dict[str, Any]] = Field(default_factory=list)
    expires_at: datetime
    is_expired: bool = False
    confirmed_at: datetime | None = None
    paid_at: datetime | None = None
    cancelled_at: datetime | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    payment_reference: str | None = None
    payment_status: str | None = None
    failure_reason: str | None = None
    sandbox_payment: SandboxPaymentSummary | None = None
    reservations: list[ReservationSummary] = Field(default_factory=list)
    fulfillment_groups: list[MerchantFulfillmentGroupRead] = Field(default_factory=list)
    state_events: list[CheckoutStateEventItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class SandboxWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=4, max_length=128)
    event_type: Literal["payment.captured", "payment.failed", "payment.pending"]
    payment_reference: str = Field(..., min_length=4, max_length=128)
    failure_reason: str | None = Field(default=None, max_length=500)
    signature: str | None = Field(default=None, max_length=256)


class SandboxWebhookResponse(BaseModel):
    sandbox_mode: Literal[True] = True
    event_id: str
    event_type: str
    processing_status: str
    duplicate_event: bool = False
    payment_reference: str
    payment_status: str
    checkout_id: uuid.UUID | None = None
    checkout_status: str | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    message: str
