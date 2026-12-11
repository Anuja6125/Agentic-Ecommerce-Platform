from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor

UpiFlowType = Literal["UPI_INTENT", "UPI_COLLECT", "UPI_AUTOPAY"]


class UpiVpaValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vpa: str = Field(..., min_length=5, max_length=120)
    idempotency_key: str = Field(..., min_length=8, max_length=128)


class UpiVpaValidationResponse(BaseModel):
    vpa: str
    syntax_valid: bool
    psp_handle: str | None = None
    idempotency_key: str
    live_psp_verification: Literal["not_configured"] = "not_configured"


class PaymentSettlementStatusResponse(BaseModel):
    module: ModuleDescriptor
    currency: Literal["INR"] = "INR"
    supported_upi_flows: list[UpiFlowType]
    psp_gateway_status: Literal["sandbox_not_configured"] = "sandbox_not_configured"
    data_residency_region: str
