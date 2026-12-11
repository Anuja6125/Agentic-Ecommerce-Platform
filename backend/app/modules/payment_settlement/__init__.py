"""Module 8: Payment & Settlement Engine (UPI rails boundary)."""

from app.modules.payment_settlement.interfaces import PaymentSettlementProtocol
from app.modules.payment_settlement.router import router
from app.modules.payment_settlement.service import (
    MODULE_DESCRIPTOR,
    PaymentSettlementService,
)

__all__ = [
    "MODULE_DESCRIPTOR",
    "PaymentSettlementProtocol",
    "PaymentSettlementService",
    "router",
]
