from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.payment_settlement.schemas import (
    PaymentSettlementStatusResponse,
    UpiVpaValidationRequest,
    UpiVpaValidationResponse,
)


class PaymentSettlementProtocol(Protocol):
    """Typed boundary contract for Payment & Settlement Engine."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> PaymentSettlementStatusResponse: ...

    def validate_upi_vpa(self, payload: UpiVpaValidationRequest) -> UpiVpaValidationResponse: ...
