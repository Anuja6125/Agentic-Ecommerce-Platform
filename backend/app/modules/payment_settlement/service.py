from __future__ import annotations

import re

from app.core.config import Settings
from app.core.schemas import ModuleDescriptor
from app.modules.payment_settlement.schemas import (
    PaymentSettlementStatusResponse,
    UpiVpaValidationRequest,
    UpiVpaValidationResponse,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="payment_settlement",
    name="Payment & Settlement Engine",
    number=8,
    api_prefix="/api/v1/payments",
    database_schema="payments",
    stage="foundation",
    responsibility=(
        "Manages idempotent UPI Intent/Collect/Autopay payment contracts, webhook "
        "verification, split-merchant settlement records, and refund orchestration."
    ),
    extraction_target="payment-settlement-service",
)

_UPI_VPA_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{2,64}@[a-zA-Z0-9]{2,32}$")


class PaymentSettlementService:
    """UPI payment contract boundary without fake live PSP calls."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> PaymentSettlementStatusResponse:
        return PaymentSettlementStatusResponse(
            module=MODULE_DESCRIPTOR,
            supported_upi_flows=["UPI_INTENT", "UPI_COLLECT", "UPI_AUTOPAY"],
            data_residency_region=self._settings.aws_region,
        )

    def validate_upi_vpa(self, payload: UpiVpaValidationRequest) -> UpiVpaValidationResponse:
        candidate = payload.vpa.strip().lower()
        is_valid = bool(_UPI_VPA_PATTERN.match(candidate))
        handle = candidate.split("@", 1)[1] if is_valid else None
        return UpiVpaValidationResponse(
            vpa=candidate,
            syntax_valid=is_valid,
            psp_handle=handle,
            idempotency_key=payload.idempotency_key,
        )
