from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.domains.payments.models import Payment
from app.domains.payments.schemas import PaymentCreateRequest


class PaymentRepository:
    """Data-access repository for idempotent Payment Management records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_payment(self, payload: PaymentCreateRequest) -> Payment:
        payment = Payment(
            order_id=payload.order_id,
            user_id=payload.user_id,
            provider=payload.provider,
            payment_method=payload.payment_method,
            razorpay_order_id=payload.razorpay_order_id,
            provider_payment_id=payload.provider_payment_id,
            transaction_reference=payload.transaction_reference,
            idempotency_key=payload.idempotency_key,
            amount=payload.amount,
            currency=payload.currency,
            upi_vpa_masked=payload.upi_vpa_masked,
            status="CREATED",
        )
        self._session.add(payment)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "Payment violates uniqueness or idempotency constraint.",
                details={"idempotency_key": payload.idempotency_key},
            ) from exc
        await self._session.refresh(payment)
        return payment

    async def get_by_idempotency_key(self, idempotency_key: str) -> Payment | None:
        stmt = select(Payment).where(Payment.idempotency_key == idempotency_key)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_payment_by_id(self, payment_id: uuid.UUID) -> Payment:
        payment = await self._session.get(Payment, payment_id)
        if payment is None:
            raise NotFoundError(f"Payment '{payment_id}' was not found.")
        return payment
