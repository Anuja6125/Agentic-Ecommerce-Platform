from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor


class CartItemProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: str = Field(..., min_length=2, max_length=64)
    sku: str = Field(..., min_length=2, max_length=64)
    quantity: int = Field(..., ge=1, le=100)
    unit_price_inr: Decimal = Field(..., gt=0)


class GuardrailEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=3, max_length=64)
    currency: Literal["INR"] = "INR"
    budget_ceiling_inr: Decimal = Field(..., gt=0)
    items: list[CartItemProposal] = Field(..., min_length=1, max_length=25)


class GuardrailViolation(BaseModel):
    rule_id: str
    message: str


class GuardrailEvaluationResponse(BaseModel):
    approved: bool
    computed_total_inr: Decimal
    merchant_count: int
    violations: list[GuardrailViolation] = Field(default_factory=list)


class GuardrailLedgerStatusResponse(BaseModel):
    module: ModuleDescriptor
    deterministic_rules: list[str]
    max_quantity_per_sku: int
    max_single_order_inr: Decimal
