from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor


class UserPreferenceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=3, max_length=64)
    preferred_locale: str = Field(default="en-IN", pattern=r"^[a-z]{2}-[A-Z]{2}$")
    currency: Literal["INR"] = "INR"
    default_budget_ceiling_inr: Decimal = Field(default=Decimal("10000.00"), gt=0)
    preferred_brands: list[str] = Field(default_factory=list, max_length=25)
    dpdp_personalization_consent: bool = Field(default=False)


class PreferenceValidationResponse(BaseModel):
    valid: bool
    normalized_profile: UserPreferenceProfile
    storage_status: Literal["schema_ready_no_persistence_yet"] = "schema_ready_no_persistence_yet"


class UserMemoryStatusResponse(BaseModel):
    module: ModuleDescriptor
    vector_dimension: int
    consent_framework: Literal["India_DPDP_2023_aligned"] = "India_DPDP_2023_aligned"
