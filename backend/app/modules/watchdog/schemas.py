from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

WatchRuleType = Literal["PRICE_DROP", "RESTOCK", "BOTH"]
WatchRuleStatus = Literal["ACTIVE", "PAUSED", "TRIGGERED", "EXPIRED", "CANCELLED"]
WatchChannel = Literal["IN_APP", "WHATSAPP"]


class WatchRuleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    product_id: uuid.UUID
    product_variant_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    rule_type: WatchRuleType = "PRICE_DROP"
    target_price: Decimal | None = Field(default=None, gt=0)
    notification_channels: list[WatchChannel] = Field(default_factory=lambda: ["IN_APP"])
    expires_in_days: int | None = Field(default=30, ge=1, le=365)
    expires_at: datetime | None = None
    auto_order_enabled: bool = False
    auto_order_max_inr: Decimal | None = Field(default=None, gt=0)
    auto_order_consent_confirmed: bool = False
    auto_order_payment_auth_ref: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_rule_requirements(self) -> WatchRuleCreateRequest:
        if self.rule_type in {"PRICE_DROP", "BOTH"} and self.target_price is None:
            raise ValueError("target_price (INR) is required for PRICE_DROP and BOTH rules.")
        if not self.notification_channels:
            raise ValueError("At least one notification channel is required.")
        if self.auto_order_enabled:
            if not self.auto_order_consent_confirmed:
                raise ValueError(
                    "Explicit user confirmation (auto_order_consent_confirmed=true) is required "
                    "to configure an auto-order pre-authorization request."
                )
            if self.auto_order_max_inr is None:
                raise ValueError("auto_order_max_inr spending cap is required for auto-order.")
        return self


class WatchRuleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    target_price: Decimal | None = Field(default=None, gt=0)
    merchant_id: uuid.UUID | None = None
    notification_channels: list[WatchChannel] | None = None
    expires_at: datetime | None = None
    auto_order_enabled: bool | None = None
    auto_order_max_inr: Decimal | None = Field(default=None, gt=0)
    auto_order_consent_confirmed: bool | None = None
    auto_order_payment_auth_ref: str | None = Field(default=None, max_length=128)


class WatchRuleActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=255)


class WatchRuleRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str | None = None
    product_brand: str | None = None
    product_variant_id: uuid.UUID | None = None
    variant_name: str | None = None
    sku: str | None = None
    merchant_id: uuid.UUID | None = None
    merchant_name: str | None = None
    rule_type: str
    target_price: Decimal | None = None
    currency: str = "INR"
    notification_channels: list[str]
    status: str
    expires_at: datetime | None = None
    last_checked_price: Decimal | None = None
    last_checked_at: datetime | None = None
    last_in_stock: bool | None = None
    last_triggered_price: Decimal | None = None
    last_triggered_stock: bool | None = None
    trigger_count: int
    retry_count: int
    last_error: str | None = None
    auto_order_enabled: bool
    auto_order_max_inr: Decimal | None = None
    auto_order_consent_confirmed: bool
    auto_order_available: bool = False
    auto_order_disclosure: str = (
        "Auto-order execution is DISABLED: live UPI AutoPay / payment mandate authorization "
        "is not configured in this local environment. Alerts never authorize purchases."
    )
    triggered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WatchRuleEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    alert_id: uuid.UUID
    user_id: uuid.UUID
    event_type: str
    merchant_id: uuid.UUID | None = None
    previous_price: Decimal | None = None
    current_price: Decimal | None = None
    previous_in_stock: bool | None = None
    current_in_stock: bool | None = None
    trigger_reason: str | None = None
    worker_id: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class PriceHistoryPointRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    product_variant_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str | None = None
    selling_price: Decimal
    mrp: Decimal
    currency: str = "INR"
    available_quantity: int
    in_stock: bool
    source: str
    recorded_at: datetime


class ProductPriceHistoryResponse(BaseModel):
    product_id: uuid.UUID
    product_name: str
    current_lowest_price_inr: Decimal | None = None
    historical_min_price_inr: Decimal | None = None
    historical_max_price_inr: Decimal | None = None
    historical_avg_price_inr: Decimal | None = None
    current_in_stock: bool = False
    points: list[PriceHistoryPointRead] = Field(default_factory=list)
    recommendation: str
    advisory_only_notice: str = (
        "Advisory only — Watchdog summaries never authorize purchases or initiate payment."
    )


class WatchdogPollRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    worker_id: str
    trigger_source: str
    status: str
    rules_claimed: int
    rules_processed: int
    alerts_triggered: int
    errors_count: int
    recovered_stale_locks: int
    started_at: datetime
    completed_at: datetime | None = None
    error_summary: str | None = None


class WatchdogPollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_id: str | None = Field(default=None, max_length=128)
    trigger_source: Literal["MANUAL", "SCHEDULER", "RECOVERY"] = "MANUAL"
    batch_size: int | None = Field(default=None, ge=1, le=500)


class WatchdogStatusResponse(BaseModel):
    worker_running: bool
    scheduler_mode: str = "local_in_process_asyncio_scheduler"
    poll_interval_seconds: int
    lease_seconds: int
    auto_order_payment_auth_enabled: bool
    monitoring_disclosure: str = (
        "Local PostgreSQL-backed monitoring worker active (SELECT ... FOR UPDATE SKIP LOCKED). "
        "No live external merchant webhook feed or UPI AutoPay mandate rail is connected."
    )
    rule_counts_by_status: dict[str, int] = Field(default_factory=dict)
    recent_poll_runs: list[WatchdogPollRunRead] = Field(default_factory=list)


class AutoOrderEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    actor_type: Literal["USER", "AGENT", "LLM", "WATCHDOG_WORKER"] = "WATCHDOG_WORKER"
    explicit_checkout_confirmation: bool = False


class AutoOrderEvaluateResponse(BaseModel):
    alert_id: uuid.UUID
    authorized: bool
    blocked_reason_code: str | None = None
    message: str
    live_total_inr: Decimal | None = None
    auto_order_max_inr: Decimal | None = None
    payment_auth_rail_available: bool = False


class WatchdogConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    granted: bool
    source_channel: str = Field(default="web", max_length=32)


class WatchdogConsentResponse(BaseModel):
    user_id: uuid.UUID
    consent_type: str = "MARKETING_WHATSAPP"
    granted: bool
    updated_at: datetime


class WatchdogRecommendationResponse(BaseModel):
    user_id: uuid.UUID
    active_rule_count: int
    triggered_rule_count: int
    summary: str
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    advisory_only: bool = True
    disclaimer: str = (
        "Watchdog agent is strictly advisory and never authorizes checkout or payments."
    )
