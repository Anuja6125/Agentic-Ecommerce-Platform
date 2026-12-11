from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Strict Beckn / ONDC v1.2.0 Protocol Envelope Schemas
# (No invented protocol fields; follows ONDC Retail v1.2.0 Context & ACK/NACK)
# ---------------------------------------------------------------------------

BecknAction = Literal[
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
]

BecknCallbackAction = Literal[
    "on_search",
    "on_select",
    "on_init",
    "on_confirm",
    "on_status",
    "on_cancel",
    "on_update",
]


class BecknContext(BaseModel):
    """Standard Beckn v1.2.0 Context object."""

    model_config = ConfigDict(extra="forbid")

    domain: str = Field(default="ONDC:RET10", min_length=3, max_length=32)
    country: str = Field(default="IND", min_length=3, max_length=3)
    city: str = Field(default="std:080", min_length=2, max_length=32)
    action: BecknAction
    core_version: str = Field(default="1.2.0", min_length=3, max_length=16)
    bap_id: str = Field(..., min_length=3, max_length=255)
    bap_uri: str = Field(..., min_length=7, max_length=512)
    bpp_id: str | None = Field(default=None, max_length=255)
    bpp_uri: str | None = Field(default=None, max_length=512)
    transaction_id: str = Field(..., min_length=8, max_length=64)
    message_id: str = Field(..., min_length=8, max_length=64)
    timestamp: str = Field(..., min_length=10, max_length=64)
    ttl: str = Field(default="PT30S", min_length=2, max_length=32)


class BecknAckStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ACK", "NACK"]


class BecknAckMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ack: BecknAckStatus


class BecknError(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(default="CONTEXT-ERROR")
    code: str
    path: str | None = None
    message: str


class BecknAckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: BecknAckMessage
    error: BecknError | None = None


class BecknCallbackEnvelope(BaseModel):
    """Inbound Beckn v1.2.0 callback payload (on_search..on_update)."""

    model_config = ConfigDict(extra="forbid")

    context: BecknContext
    message: dict[str, Any] = Field(default_factory=dict)
    error: BecknError | None = None


# ---------------------------------------------------------------------------
# Normalized Offer, Quote, and Buyer App API Schemas
# ---------------------------------------------------------------------------


class OndcNormalizedOffer(BaseModel):
    """Normalized ONDC seller offer mapped onto existing platform catalog metadata."""

    bpp_id: str
    bpp_uri: str
    provider_id: str
    provider_name: str
    merchant_id: uuid.UUID | None = None
    merchant_code: str | None = None
    product_id: uuid.UUID | None = None
    product_variant_id: uuid.UUID | None = None
    item_id: str
    title: str
    brand: str | None = None
    category: str | None = None
    sku: str | None = None
    price_inr: Decimal
    mrp_inr: Decimal | None = None
    currency: str = "INR"
    gst_rate_pct: Decimal = Decimal("18.00")
    shipping_charge_inr: Decimal = Decimal("0.00")
    in_stock: bool = True
    available_quantity: int = 0
    fulfillment_id: str
    fulfillment_type: str = "Delivery"
    estimated_delivery_label: str = "Estimated 2–4 business days (not guaranteed)"
    return_window_days: int = 7
    returnable: bool = True
    cancellable: bool = True
    is_inventory_reserved: bool = False
    network_label: str = "ONDC Simulator (Local)"
    simulated: bool = True


class OndcSimulationFaults(BaseModel):
    """Optional fault-injection controls for deterministic simulator testing & demo."""

    delay_ms: int = Field(default=0, ge=0, le=3000)
    timeout_bpp_ids: list[str] = Field(default_factory=list)
    fail_bpp_ids: list[str] = Field(default_factory=list)
    invalid_signature_bpp_ids: list[str] = Field(default_factory=list)
    price_drift_inr: Decimal | None = Field(default=None)
    stock_override: int | None = Field(default=None, ge=0)
    defer_callback: bool = Field(
        default=False,
        description="If true on confirm, returns signed callback payload without auto-ingesting.",
    )


class OndcSearchRequest(BaseModel):
    user_id: uuid.UUID
    query: str = Field(..., min_length=1, max_length=200)
    city: str = Field(default="std:080", max_length=32)
    domain: str = Field(default="ONDC:RET10", max_length=32)
    max_price_inr: Decimal | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, max_length=100)
    simulation: OndcSimulationFaults | None = None


class OndcSearchResponse(BaseModel):
    transaction_id: str
    correlation_id: str
    message_id: str
    lifecycle_state: str
    environment: str
    protocol_version: str
    domain: str
    simulated: bool
    simulation_disclosure: str
    sellers_queried: int
    sellers_responded: int
    sellers_failed: list[dict[str, Any]] = Field(default_factory=list)
    offers: list[OndcNormalizedOffer] = Field(default_factory=list)
    disclaimer: str = (
        "ONDC search results are point-in-time seller offers, NOT confirmed orders "
        "or guaranteed inventory reservations."
    )


class OndcSelectItemInput(BaseModel):
    bpp_id: str = Field(..., min_length=3, max_length=255)
    provider_id: str = Field(..., min_length=1, max_length=128)
    item_id: str = Field(..., min_length=1, max_length=128)
    fulfillment_id: str = Field(..., min_length=1, max_length=128)
    quantity: int = Field(default=1, ge=1, le=20)


class OndcSelectRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    items: list[OndcSelectItemInput] = Field(..., min_length=1, max_length=10)
    simulation: OndcSimulationFaults | None = None


class OndcSellerQuoteRead(BaseModel):
    bpp_id: str
    bpp_uri: str
    provider_id: str
    provider_name: str
    merchant_id: uuid.UUID | None = None
    quote_ref: str
    subtotal_inr: Decimal
    gst_amount_inr: Decimal
    shipping_charge_inr: Decimal
    total_inr: Decimal
    currency: str = "INR"
    price_changed: bool = False
    price_change_detail: str | None = None
    stock_available: bool = True
    estimated_delivery_label: str
    status: str = "QUOTED"
    error_message: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)


class OndcSelectResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    seller_quotes: list[OndcSellerQuoteRead] = Field(default_factory=list)
    grand_total_inr: Decimal
    currency: str = "INR"
    revalidation_warnings: list[str] = Field(default_factory=list)
    has_blocking_issues: bool = False
    partial_seller_failures: list[dict[str, Any]] = Field(default_factory=list)


class OndcInitRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    shipping_address_id: uuid.UUID | None = None
    payment_method: Literal["UPI", "CARD", "NETBANKING", "WALLET"] = "UPI"
    simulation: OndcSimulationFaults | None = None


class OndcInitResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    checkout_session_id: uuid.UUID | None = None
    requires_explicit_user_confirmation: bool = True
    grand_total_inr: Decimal
    subtotal_inr: Decimal
    gst_amount_inr: Decimal
    shipping_amount_inr: Decimal
    currency: str = "INR"
    seller_terms: list[dict[str, Any]] = Field(default_factory=list)
    partial_seller_failures: list[dict[str, Any]] = Field(default_factory=list)
    revalidation_warnings: list[str] = Field(default_factory=list)


class OndcConfirmRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    explicit_user_confirmation: bool = Field(
        default=False,
        description="Must be explicitly true from a verified USER action before confirming.",
    )
    confirmation_actor: Literal["USER", "AGENT", "SYSTEM"] = "USER"
    payment_method: Literal["UPI", "CARD", "NETBANKING", "WALLET"] = "UPI"
    simulate_payment_outcome: Literal["SUCCESS", "FAILED", "PENDING"] = "SUCCESS"
    simulation: OndcSimulationFaults | None = None

    @field_validator("idempotency_key")
    @classmethod
    def _clean_idem_key(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 6:
            raise ValueError("idempotency_key must be at least 6 non-whitespace characters.")
        return cleaned


class OndcConfirmResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    idempotent_replay: bool = False
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    order_status: str | None = None
    payment_id: uuid.UUID | None = None
    payment_status: str | None = None
    payable_amount_inr: Decimal
    currency: str = "INR"
    fulfillment_groups: list[dict[str, Any]] = Field(default_factory=list)
    partial_seller_failures: list[dict[str, Any]] = Field(default_factory=list)
    deferred_callbacks: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Signed callback envelopes returned when simulation.defer_callback=True.",
    )


class OndcStatusRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    bpp_id: str | None = Field(default=None, max_length=255)
    simulate_next_state: str | None = Field(
        default=None,
        description=(
            "Optional simulated seller fulfillment state: "
            "Order-picked-up, Out-for-delivery, Order-delivered."
        ),
    )
    simulation: OndcSimulationFaults | None = None


class OndcStatusResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    parent_order_status: str | None = None
    seller_fulfillments: list[dict[str, Any]] = Field(default_factory=list)


class OndcCancelRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    bpp_id: str | None = Field(
        default=None,
        description="Optional specific ONDC seller BPP ID to cancel (partial seller cancel).",
    )
    cancellation_reason_id: str = Field(default="001", max_length=32)
    reason_description: str = Field(default="Buyer requested cancellation", max_length=300)
    explicit_user_confirmation: bool = Field(default=False)
    confirmation_actor: Literal["USER", "AGENT", "SYSTEM"] = "USER"
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    simulation: OndcSimulationFaults | None = None


class OndcCancelResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    order_id: uuid.UUID | None = None
    parent_order_status: str | None = None
    cancelled_bpp_ids: list[str] = Field(default_factory=list)
    seller_fulfillments: list[dict[str, Any]] = Field(default_factory=list)


class OndcUpdateRequest(BaseModel):
    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)
    bpp_id: str = Field(..., min_length=3, max_length=255)
    update_target: Literal["fulfillment", "billing", "item"] = "fulfillment"
    instructions: str = Field(..., min_length=3, max_length=300)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    simulation: OndcSimulationFaults | None = None


class OndcUpdateResponse(BaseModel):
    transaction_id: str
    message_id: str
    lifecycle_state: str
    simulated: bool
    bpp_id: str
    update_target: str
    ack_status: str
    seller_response: dict[str, Any] = Field(default_factory=dict)


class OndcProtocolMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    transaction_id: str
    message_id: str
    direction: str
    action: str
    bpp_id: str | None = None
    ack_status: str
    signature_verified: bool
    http_status: int | None = None
    retry_count: int
    idempotency_key: str
    payload_metadata_json: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None
    occurred_at: datetime


class OndcDeadLetterRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    transaction_id: str
    message_id: str | None = None
    action: str
    bpp_id: str | None = None
    reason_code: str
    error_detail: str
    retry_attempts: int
    resolved: bool
    metadata_json: dict[str, Any]
    created_at: datetime


class OndcTransactionSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    transaction_id: str
    user_id: uuid.UUID
    correlation_id: str
    environment: str
    domain: str
    protocol_version: str
    city: str
    lifecycle_state: str
    selected_bpp_id: str | None = None
    checkout_session_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    quoted_total_inr: Decimal | None = None
    currency: str
    simulated: bool
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class OndcTransactionDetailResponse(BaseModel):
    transaction: OndcTransactionSummaryRead
    offers: list[dict[str, Any]] = Field(default_factory=list)
    selected_quote: dict[str, Any] = Field(default_factory=dict)
    seller_orders: dict[str, Any] = Field(default_factory=dict)
    messages: list[OndcProtocolMessageRead] = Field(default_factory=list)
    dead_letters: list[OndcDeadLetterRead] = Field(default_factory=list)
    simulation_disclosure: str


class OndcNetworkHealthResponse(BaseModel):
    environment: str
    protocol_version: str
    domain: str
    bap_id: str
    bap_uri: str
    signing_algorithm: str = "ed25519"
    digest_algorithm: str = "BLAKE-512"
    bap_key_configured: bool
    sandbox_credentials_configured: bool
    live_network_connected: bool
    connectivity_status: Literal["SIMULATOR_ONLY", "SANDBOX_REACHABLE", "SANDBOX_UNREACHABLE"]
    connectivity_detail: str
    simulated_sellers: list[dict[str, Any]] = Field(default_factory=list)
    transaction_count: int = 0
    dead_letter_count: int = 0
