from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PaymentProvider = Literal["RAZORPAY", "PHONEPE", "PAYU", "CASHFREE", "UPI_DIRECT", "DEMO"]
PaymentMethod = Literal["UPI", "CARD", "NETBANKING", "WALLET", "COD"]
PaymentStatus = Literal[
    "CREATED",
    "INITIATED",
    "AUTHORIZED",
    "CAPTURED",
    "FAILED",
    "CANCELLED",
    "PARTIALLY_REFUNDED",
    "REFUNDED",
]


class PaymentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID
    user_id: uuid.UUID
    provider: PaymentProvider = "RAZORPAY"
    payment_method: PaymentMethod = "UPI"
    razorpay_order_id: str | None = Field(default=None, max_length=128)
    provider_payment_id: str | None = Field(default=None, max_length=128)
    transaction_reference: str | None = Field(default=None, max_length=128)
    idempotency_key: str = Field(..., min_length=6, max_length=128)
    amount: Decimal = Field(..., gt=Decimal("0.00"))
    currency: Literal["INR"] = "INR"
    upi_vpa_masked: str | None = Field(default=None, max_length=128)


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    user_id: uuid.UUID
    provider: str
    payment_method: str
    razorpay_order_id: str | None
    provider_payment_id: str | None
    transaction_reference: str | None
    idempotency_key: str
    amount: Decimal
    currency: str
    status: str
    upi_vpa_masked: str | None
    captured_at: datetime | None
    created_at: datetime
    updated_at: datetime
