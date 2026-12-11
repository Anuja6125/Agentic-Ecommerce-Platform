from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PaymentProviderId = Literal["local_sandbox", "razorpay_test", "cashfree_sandbox"]
UpiAppChoice = Literal["GPAY", "PHONEPE", "PAYTM", "BHIM", "CRED", "ANY"]

_PROHIBITED_SENSITIVE_FIELDS = {
    "upi_pin",
    "mpin",
    "pin",
    "card_number",
    "pan",
    "cvv",
    "cvc",
    "expiry_cvv",
    "raw_card",
}


class PaymentProviderCapabilityRead(BaseModel):
    provider_id: PaymentProviderId
    display_name: str
    db_provider_code: str
    is_sandbox: bool
    credentials_configured: bool
    health_status: Literal["HEALTHY", "UNCONFIGURED", "DEGRADED", "UNAVAILABLE"]
    health_detail: str
    upi_intent: bool
    upi_collect: bool
    rupay_credit_card_on_upi: bool
    rupay_cc_disclosure: str
    upi_autopay: bool
    autopay_disclosure: str
    refunds: bool
    settlement_reports: bool
    supported_upi_apps: list[str] = Field(default_factory=list)
    mode_disclosure: str


class PaymentProvidersListResponse(BaseModel):
    default_provider: PaymentProviderId
    auto_order_payment_auth_enabled: bool
    upi_autopay_enabled: bool
    sandbox_only_enforced: bool = True
    providers: list[PaymentProviderCapabilityRead] = Field(default_factory=list)


class UpiSimulationFaults(BaseModel):
    """Optional fault injection for local sandbox testing (never runs in live PSPs)."""

    provider_unavailable: bool = False
    provider_timeout: bool = False
    force_expiry_immediately: bool = False


class UpiIntentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    user_id: uuid.UUID
    checkout_id: uuid.UUID
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    provider: PaymentProviderId | None = None
    upi_app: UpiAppChoice = "ANY"
    expected_amount_inr: Decimal | None = Field(default=None, gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    explicit_user_confirmation: bool = Field(default=False)
    confirmation_actor: Literal["USER", "AGENT", "SYSTEM"] = "USER"
    return_url: str | None = Field(default=None, max_length=512)
    simulation: UpiSimulationFaults | None = None

    @field_validator("idempotency_key")
    @classmethod
    def _clean_key(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 6:
            raise ValueError("idempotency_key must be at least 6 characters.")
        return cleaned

    def has_prohibited_sensitive_fields(self) -> list[str]:
        extras = set((self.model_extra or {}).keys())
        return sorted(k for k in extras if k.lower() in _PROHIBITED_SENSITIVE_FIELDS)


class UpiCollectCreateRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    user_id: uuid.UUID
    checkout_id: uuid.UUID
    vpa: str = Field(..., min_length=5, max_length=100)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    provider: PaymentProviderId | None = None
    expected_amount_inr: Decimal | None = Field(default=None, gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    explicit_user_confirmation: bool = Field(default=False)
    confirmation_actor: Literal["USER", "AGENT", "SYSTEM"] = "USER"
    simulation: UpiSimulationFaults | None = None

    def has_prohibited_sensitive_fields(self) -> list[str]:
        extras = set((self.model_extra or {}).keys())
        return sorted(k for k in extras if k.lower() in _PROHIBITED_SENSITIVE_FIELDS)


class UpiPaymentInitiationResponse(BaseModel):
    payment_id: uuid.UUID
    payment_reference: str
    provider: str
    provider_order_id: str | None = None
    provider_payment_id: str | None = None
    checkout_id: uuid.UUID
    upi_flow: Literal["UPI_INTENT", "UPI_COLLECT"]
    upi_app: str | None = None
    upi_vpa_masked: str | None = None
    intent_uri: str | None = None
    payment_link: str | None = None
    status: str
    amount_inr: Decimal
    currency: str = "INR"
    expires_at: datetime | None = None
    idempotent_replay: bool = False
    is_sandbox: bool = True
    sandbox_disclosure: str
    client_redirect_warning: str = (
        "Client return or deep-link redirect NEVER proves payment completion. "
        "Final capture requires verified server-side provider status or authenticated webhook."
    )


class UpiReturnRequest(BaseModel):
    user_id: uuid.UUID
    client_reported_status: Literal["SUCCESS", "PENDING", "FAILED", "CANCELLED"] = "SUCCESS"
    deep_link_params: dict[str, Any] = Field(default_factory=dict)


class UpiReturnResponse(BaseModel):
    payment_reference: str
    client_reported_status: str
    client_redirect_trusted: bool = False
    verified_provider_status: str
    internal_payment_status: str
    order_id: uuid.UUID | None = None
    verification_source: str = "SERVER_PROVIDER_POLL"
    message: str


class PaymentLedgerEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    checkout_session_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    provider: str
    event_type: str
    from_status: str | None = None
    to_status: str
    amount: Decimal
    currency: str
    actor_type: str
    actor_id: str | None = None
    idempotency_key: str
    metadata_json: dict[str, Any]
    occurred_at: datetime


class UpiRefundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    order_id: uuid.UUID
    provider_refund_id: str | None = None
    idempotency_key: str
    amount: Decimal
    currency: str
    status: str
    reason: str | None = None
    requires_human_approval: bool
    approval_status: str
    processed_at: datetime | None = None
    created_at: datetime


class PaymentReceiptResponse(BaseModel):
    payment_id: uuid.UUID
    payment_reference: str
    provider: str
    provider_order_id: str | None = None
    provider_payment_id: str | None = None
    checkout_session_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    payment_method: str
    upi_flow: str | None = None
    upi_app: str | None = None
    upi_vpa_masked: str | None = None
    intent_uri: str | None = None
    status: str
    amount_inr: Decimal
    currency: str
    captured_at: datetime | None = None
    expires_at: datetime | None = None
    failure_code: str | None = None
    failure_reason: str | None = None
    is_sandbox: bool = True
    sandbox_disclosure: str
    refunded_total_inr: Decimal = Decimal("0.00")
    refundable_remaining_inr: Decimal = Decimal("0.00")
    refunds: list[UpiRefundRead] = Field(default_factory=list)
    ledger_events: list[PaymentLedgerEventRead] = Field(default_factory=list)


class ProviderWebhookPayload(BaseModel):
    event_id: str = Field(..., min_length=4, max_length=128)
    event_type: Literal[
        "payment.pending",
        "payment.captured",
        "payment.failed",
        "payment.expired",
        "payment.cancelled",
        "refund.succeeded",
        "refund.failed",
    ]
    payment_reference: str = Field(..., min_length=4, max_length=128)
    provider_payment_id: str | None = None
    provider_refund_id: str | None = None
    amount_inr: Decimal = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    failure_code: str | None = None
    failure_reason: str | None = None
    occurred_at: datetime | None = None


class ProviderWebhookResponse(BaseModel):
    provider: str
    event_id: str
    event_type: str
    processing_status: Literal["PROCESSED", "IGNORED", "FAILED"]
    signature_verified: bool
    duplicate_event: bool = False
    out_of_order_or_contradictory: bool = False
    payment_reference: str
    payment_status: str | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    refund_id: uuid.UUID | None = None
    refund_status: str | None = None
    message: str


class UpiRefundCreateRequest(BaseModel):
    user_id: uuid.UUID
    amount_inr: Decimal | None = Field(
        default=None,
        gt=0,
        description="Omit for full remaining refund; specify for partial refund.",
    )
    reason: str = Field(default="Buyer requested refund", min_length=3, max_length=300)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    confirm_provider_immediately: bool = Field(
        default=False,
        description=(
            "If false, refund stays PROCESSING until verified provider refund webhook arrives."
        ),
    )


class SettlementReportRowInput(BaseModel):
    settlement_reference: str = Field(..., min_length=3, max_length=128)
    provider_payment_id: str | None = Field(default=None, max_length=128)
    provider_refund_id: str | None = Field(default=None, max_length=128)
    payment_reference: str | None = Field(default=None, max_length=128)
    row_type: Literal["PAYMENT", "REFUND"] = "PAYMENT"
    gross_amount_inr: Decimal = Field(..., ge=0)
    platform_fee_inr: Decimal = Field(default=Decimal("0.00"), ge=0)
    gst_on_fee_inr: Decimal = Field(default=Decimal("0.00"), ge=0)
    net_amount_inr: Decimal = Field(..., ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    utr_number: str | None = Field(default=None, max_length=128)


class SettlementImportRequest(BaseModel):
    provider: PaymentProviderId = "local_sandbox"
    report_reference: str = Field(..., min_length=4, max_length=128)
    report_date: str = Field(..., min_length=8, max_length=32)
    rows: list[SettlementReportRowInput] = Field(default_factory=list, max_length=500)
    auto_generate_from_sandbox: bool = Field(
        default=False,
        description="When true and rows is empty, generates a labelled local sandbox report.",
    )


class SettlementExceptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_id: uuid.UUID
    payment_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    provider_payment_id: str | None = None
    provider_refund_id: str | None = None
    settlement_reference: str | None = None
    utr_number: str | None = None
    exception_type: str
    expected_amount: Decimal
    reported_amount: Decimal
    discrepancy_amount: Decimal
    currency: str
    status: str
    details_json: dict[str, Any]
    created_at: datetime


class SettlementBatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    report_reference: str
    report_date: str
    status: str
    total_rows: int
    matched_count: int
    exception_count: int
    unmatched_count: int
    short_paid_count: int
    overpaid_count: int
    duplicate_count: int
    total_gross_inr: Decimal
    total_net_inr: Decimal
    currency: str
    simulated: bool
    summary_json: dict[str, Any]
    exceptions: list[SettlementExceptionRead] = Field(default_factory=list)
    created_at: datetime


class AutoPayCapabilitiesResponse(BaseModel):
    upi_autopay_enabled: bool
    auto_order_payment_auth_enabled: bool
    provider_mandate_support_verified: bool = False
    max_per_order_cap_inr: Decimal
    monthly_cap_inr: Decimal
    allowed_operations: list[str] = Field(default_factory=list)
    disabled_reason: str
    llm_guardrail_notice: str = (
        "LLM agents and watchdogs can NEVER create UPI AutoPay mandates, approve debits, "
        "or treat saved payment methods or price alerts as purchase authorization."
    )


class AutoPayMandateCreateRequest(BaseModel):
    user_id: uuid.UUID
    provider: PaymentProviderId = "local_sandbox"
    max_per_order_inr: Decimal = Field(..., gt=0)
    monthly_cap_inr: Decimal = Field(..., gt=0)
    explicit_user_confirmation: bool = False
    confirmation_actor: Literal["USER", "AGENT", "SYSTEM"] = "USER"
