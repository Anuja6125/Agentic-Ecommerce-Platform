from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

MerchantIntegrationType = Literal[
    "ONDC",
    "SHOPIFY",
    "WOOCOMMERCE",
    "DIRECT_D2C",
    "DEMO_MERCHANT",
]
MerchantStatus = Literal["PENDING", "ACTIVE", "SUSPENDED", "INACTIVE"]
IntegrationStatus = Literal["UNCONFIGURED", "CONFIGURED", "ACTIVE", "ERROR", "DISABLED"]
AuthScheme = Literal["API_KEY", "OAUTH2", "BECKN_SIGNATURE", "NONE"]


class MerchantIntegrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_type: MerchantIntegrationType
    external_merchant_id: str | None = Field(default=None, max_length=128)
    base_url: str | None = Field(default=None, max_length=512)
    mcp_endpoint_url: str | None = Field(default=None, max_length=512)
    webhook_url: str | None = Field(default=None, max_length=512)
    auth_scheme: AuthScheme = "API_KEY"
    credentials_ref: str | None = Field(default=None, max_length=255)
    status: IntegrationStatus = "CONFIGURED"
    config_json: dict[str, Any] = Field(default_factory=dict)


class MerchantSettingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_currency: Literal["INR"] = "INR"
    default_gst_rate_pct: Decimal = Field(
        default=Decimal("18.00"), ge=Decimal("0"), le=Decimal("28")
    )
    free_delivery_threshold_inr: Decimal = Field(default=Decimal("499.00"), ge=Decimal("0"))
    standard_delivery_charge_inr: Decimal = Field(default=Decimal("49.00"), ge=Decimal("0"))
    return_window_days: int = Field(default=7, ge=0, le=90)
    settlement_cycle_days: int = Field(default=2, ge=0, le=30)
    platform_commission_pct: Decimal = Field(
        default=Decimal("5.00"), ge=Decimal("0"), le=Decimal("100")
    )
    supports_cod: bool = True
    supports_upi: bool = True
    auto_accept_orders: bool = True
    serviceable_pincodes_json: list[str] = Field(default_factory=list)


class MerchantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(..., min_length=2, max_length=200)
    legal_name: str = Field(..., min_length=2, max_length=255)
    integration_type: MerchantIntegrationType
    gstin: str | None = Field(default=None, min_length=15, max_length=20)
    support_email: EmailStr
    support_phone: str | None = Field(default=None, max_length=20)
    website_url: str | None = Field(default=None, max_length=512)
    rating: Decimal = Field(default=Decimal("4.50"), ge=Decimal("0.00"), le=Decimal("5.00"))
    status: MerchantStatus = "ACTIVE"
    is_verified: bool = True
    integration: MerchantIntegrationInput | None = None
    settings: MerchantSettingInput | None = None


class MerchantIntegrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    merchant_id: uuid.UUID
    integration_type: str
    external_merchant_id: str | None
    base_url: str | None
    mcp_endpoint_url: str | None
    webhook_url: str | None
    auth_scheme: str
    status: str
    config_json: dict[str, Any]
    last_synced_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MerchantSettingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    merchant_id: uuid.UUID
    default_currency: str
    default_gst_rate_pct: Decimal
    free_delivery_threshold_inr: Decimal
    standard_delivery_charge_inr: Decimal
    return_window_days: int
    settlement_cycle_days: int
    platform_commission_pct: Decimal
    supports_cod: bool
    supports_upi: bool
    auto_accept_orders: bool
    serviceable_pincodes_json: list[str]
    created_at: datetime
    updated_at: datetime


class MerchantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    legal_name: str
    integration_type: str
    gstin: str | None
    support_email: str
    support_phone: str | None
    website_url: str | None
    rating: Decimal
    status: str
    is_verified: bool
    created_at: datetime
    updated_at: datetime
    integrations: list[MerchantIntegrationResponse] = Field(default_factory=list)
    settings: MerchantSettingResponse | None = None
