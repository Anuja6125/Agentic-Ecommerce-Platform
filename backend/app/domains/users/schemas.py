from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

ConsentType = Literal[
    "PERSONALIZATION",
    "VOICE_PROCESSING",
    "MARKETING_WHATSAPP",
    "ORDER_NOTIFICATIONS",
    "AUTONOMOUS_CHECKOUT",
    "DATA_ANALYTICS",
]


class UserProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=100)
    gender: str | None = Field(default=None, max_length=32)
    date_of_birth: date | None = None
    avatar_url: str | None = Field(default=None, max_length=512)
    preferred_city: str | None = Field(default=None, max_length=100)
    preferred_pincode: str | None = Field(default=None, max_length=12)
    bio: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class UserAddressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="Home", max_length=50)
    recipient_name: str = Field(..., min_length=1, max_length=150)
    recipient_phone: str = Field(..., min_length=7, max_length=20)
    address_line_1: str = Field(..., min_length=3, max_length=255)
    address_line_2: str | None = Field(default=None, max_length=255)
    landmark: str | None = Field(default=None, max_length=150)
    city: str = Field(..., min_length=2, max_length=100)
    state: str = Field(..., min_length=2, max_length=100)
    pincode: str = Field(..., min_length=4, max_length=12)
    country: str = Field(default="India", max_length=64)
    is_default: bool = False


class UserPreferenceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_language: str | None = Field(default=None, min_length=2, max_length=16)
    preferred_currency: Literal["INR"] | None = None
    clothing_sizes: dict[str, str] | None = None
    shoe_size: str | None = Field(default=None, max_length=20)
    preferred_brands: list[str] | None = None
    excluded_brands: list[str] | None = None
    preferred_categories: list[str] | None = None
    product_preferences: dict[str, Any] | None = None
    budget_min_inr: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    budget_max_inr: Decimal | None = Field(default=None, ge=Decimal("0.00"))

    @model_validator(mode="after")
    def validate_budget_range(self) -> UserPreferenceUpdateRequest:
        if (
            self.budget_min_inr is not None
            and self.budget_max_inr is not None
            and self.budget_max_inr < self.budget_min_inr
        ):
            raise ValueError("budget_max_inr must be greater than or equal to budget_min_inr")
        return self


class UserConsentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_type: ConsentType
    consent_version: str = Field(default="v1.0", max_length=32)
    granted: bool
    source_channel: str = Field(default="web", max_length=32)


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(..., min_length=2, max_length=150)
    email: EmailStr
    phone: str = Field(..., min_length=7, max_length=20)
    preferred_language: str = Field(default="en-IN", min_length=2, max_length=16)
    profile: UserProfileInput | None = None
    addresses: list[UserAddressInput] = Field(default_factory=list)
    preferences: UserPreferenceUpdateRequest | None = None
    consents: list[UserConsentInput] = Field(default_factory=list)


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    display_name: str | None
    gender: str | None
    date_of_birth: date | None
    avatar_url: str | None
    preferred_city: str | None
    preferred_pincode: str | None
    bio: str | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class UserAddressResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    label: str
    recipient_name: str
    recipient_phone: str
    address_line_1: str
    address_line_2: str | None
    landmark: str | None
    city: str
    state: str
    pincode: str
    country: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


class UserPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    preferred_language: str
    preferred_currency: str
    clothing_sizes: dict[str, str]
    shoe_size: str | None
    preferred_brands: list[str]
    excluded_brands: list[str]
    preferred_categories: list[str]
    product_preferences: dict[str, Any]
    budget_min_inr: Decimal | None
    budget_max_inr: Decimal | None
    created_at: datetime
    updated_at: datetime


class UserConsentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    consent_type: str
    consent_version: str
    granted: bool
    granted_at: datetime | None
    revoked_at: datetime | None
    source_channel: str
    created_at: datetime
    updated_at: datetime


class UserDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str
    phone: str
    preferred_language: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    profile: UserProfileResponse | None = None
    addresses: list[UserAddressResponse] = Field(default_factory=list)
    preferences: UserPreferenceResponse | None = None
    consents: list[UserConsentResponse] = Field(default_factory=list)
