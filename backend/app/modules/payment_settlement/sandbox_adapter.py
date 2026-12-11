from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.payments.models import Payment, PaymentTransaction

SANDBOX_WEBHOOK_SECRET = "local_sandbox_demo_webhook_secret_not_for_production"


@dataclass(frozen=True)
class PaymentAttemptResult:
    payment: Payment
    transaction: PaymentTransaction
    sandbox_mode: bool = True
    already_existed: bool = False


class PaymentGatewayAdapter(Protocol):
    """Provider-independent payment gateway boundary (live PSP adapters plug in later)."""

    @property
    def is_sandbox(self) -> bool: ...

    def compute_webhook_signature(
        self, event_id: str, payment_reference: str, event_type: str
    ) -> str: ...

    def verify_webhook_signature(
        self, *, event_id: str, payment_reference: str, event_type: str, signature: str | None
    ) -> bool: ...

    async def create_payment_attempt(
        self,
        session: AsyncSession,
        *,
        checkout_session_id: uuid.UUID,
        user_id: uuid.UUID,
        amount_inr: Decimal,
        payment_method: str,
        idempotency_key: str,
        upi_vpa_masked: str | None = None,
    ) -> PaymentAttemptResult: ...


class LocalSandboxPaymentAdapter:
    """Clearly labelled local payment sandbox. Never stores UPI PINs or raw card numbers."""

    @property
    def is_sandbox(self) -> bool:
        return True

    def compute_webhook_signature(
        self, event_id: str, payment_reference: str, event_type: str
    ) -> str:
        payload = f"{event_id}:{payment_reference}:{event_type}".encode()
        return hmac.new(SANDBOX_WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()

    def verify_webhook_signature(
        self,
        *,
        event_id: str,
        payment_reference: str,
        event_type: str,
        signature: str | None,
    ) -> bool:
        if not signature:
            return False
        expected = self.compute_webhook_signature(event_id, payment_reference, event_type)
        return hmac.compare_digest(expected, signature)

    async def create_payment_attempt(
        self,
        session: AsyncSession,
        *,
        checkout_session_id: uuid.UUID,
        user_id: uuid.UUID,
        amount_inr: Decimal,
        payment_method: str,
        idempotency_key: str,
        upi_vpa_masked: str | None = None,
    ) -> PaymentAttemptResult:
        existing = (
            await session.execute(select(Payment).where(Payment.idempotency_key == idempotency_key))
        ).scalar_one_or_none()
        if existing is not None:
            txn = (
                await session.execute(
                    select(PaymentTransaction)
                    .where(PaymentTransaction.payment_id == existing.id)
                    .limit(1)
                )
            ).scalar_one()
            return PaymentAttemptResult(
                payment=existing,
                transaction=txn,
                sandbox_mode=True,
                already_existed=True,
            )

        payment_ref = f"SBX-PAY-{uuid.uuid4().hex[:12].upper()}"
        provider_order_id = f"sbx_order_{uuid.uuid4().hex[:12]}"
        provider_payment_id = f"sbx_pay_{uuid.uuid4().hex[:12]}"

        payment = Payment(
            order_id=None,
            checkout_session_id=checkout_session_id,
            user_id=user_id,
            provider="DEMO",
            payment_method=payment_method,
            razorpay_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            transaction_reference=payment_ref,
            idempotency_key=idempotency_key,
            amount=amount_inr,
            currency="INR",
            status="INITIATED",
            upi_vpa_masked=upi_vpa_masked,
            metadata_json={
                "sandbox_mode": True,
                "disclaimer": "Local simulated payment sandbox — not real UPI/Razorpay/NPCI",
            },
        )
        session.add(payment)
        await session.flush()

        txn = PaymentTransaction(
            payment_id=payment.id,
            transaction_type="AUTHORIZE",
            transaction_reference=f"SBX-TXN-{uuid.uuid4().hex[:12].upper()}",
            provider_transaction_id=provider_payment_id,
            idempotency_key=f"txn_{idempotency_key}",
            amount=amount_inr,
            currency="INR",
            status="PENDING",
            redacted_response_json={"sandbox": True, "state": "INITIATED"},
        )
        session.add(txn)
        await session.flush()
        return PaymentAttemptResult(
            payment=payment,
            transaction=txn,
            sandbox_mode=True,
            already_existed=False,
        )
