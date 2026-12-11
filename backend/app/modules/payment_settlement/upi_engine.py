from __future__ import annotations

import json
import re
import uuid
from decimal import Decimal
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import AppError, GuardrailViolationError
from app.db.base import utc_now
from app.domains.checkout.models import CheckoutSession
from app.domains.checkout.schemas import SandboxWebhookRequest
from app.domains.operations.models import AuditLog
from app.domains.orders.models import MerchantFulfillmentGroup, Order
from app.domains.payments.models import (
    Payment,
    PaymentLedgerEvent,
    PaymentTransaction,
    PaymentWebhook,
    Refund,
    SettlementException,
    SettlementImportBatch,
    SettlementRecord,
)
from app.modules.guardrail_cart_ledger.checkout_service import CheckoutExecutionService
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import quantize_inr
from app.modules.ondc_beckn.signing import redact_sensitive_payload
from app.modules.payment_settlement.providers import (
    PaymentProviderRegistry,
    PaymentProviderUnavailableError,
    mask_upi_vpa,
)
from app.modules.payment_settlement.upi_schemas import (
    AutoPayCapabilitiesResponse,
    AutoPayMandateCreateRequest,
    PaymentLedgerEventRead,
    PaymentProviderId,
    PaymentProvidersListResponse,
    PaymentReceiptResponse,
    ProviderWebhookPayload,
    ProviderWebhookResponse,
    SettlementBatchRead,
    SettlementExceptionRead,
    SettlementImportRequest,
    SettlementReportRowInput,
    UpiCollectCreateRequest,
    UpiIntentCreateRequest,
    UpiPaymentInitiationResponse,
    UpiRefundCreateRequest,
    UpiRefundRead,
    UpiReturnRequest,
    UpiReturnResponse,
)

_UPI_VPA_RE = re.compile(r"^[a-zA-Z0-9._-]{2,64}@[a-zA-Z0-9]{2,32}$")
_TERMINAL_PAYMENT_STATUSES = {"CAPTURED", "FAILED", "EXPIRED", "CANCELLED", "REFUNDED"}


class UpiPaymentSettlementEngine:
    """Step 12 Native UPI Payment, Webhook Ledger, Refund & Settlement Reconciliation Engine."""

    def __init__(
        self,
        settings: Settings,
        checkout_service: CheckoutExecutionService,
        registry: PaymentProviderRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._checkout_service = checkout_service
        self.registry = registry or PaymentProviderRegistry(settings)

    async def _append_ledger(
        self,
        session: AsyncSession,
        *,
        payment: Payment,
        event_type: str,
        from_status: str | None,
        to_status: str,
        amount: Decimal,
        actor_type: str,
        actor_id: str | None,
        idempotency_key: str,
        metadata: dict[str, Any] | None = None,
    ) -> PaymentLedgerEvent:
        existing = (
            await session.execute(
                select(PaymentLedgerEvent).where(
                    PaymentLedgerEvent.idempotency_key == idempotency_key
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        ev = PaymentLedgerEvent(
            payment_id=payment.id,
            checkout_session_id=payment.checkout_session_id,
            order_id=payment.order_id,
            provider=payment.provider,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            amount=quantize_inr(amount),
            currency=payment.currency,
            actor_type=actor_type,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
            metadata_json=redact_sensitive_payload(metadata or {}),
            occurred_at=utc_now(),
        )
        session.add(ev)
        return ev

    async def _audit(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                metadata_json=redact_sensitive_payload(metadata or {}),
            )
        )

    def _validate_no_pci_or_pin(self, bad_fields: list[str]) -> None:
        if bad_fields:
            raise AppError(
                "UPI PINs, raw card numbers, and CVV credentials are strictly prohibited "
                "and must never be sent to or stored by the application.",
                error_code="PCI_SENSITIVE_DATA_PROHIBITED",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                details={"prohibited_fields": bad_fields},
            )

    async def _require_checkout_for_upi(
        self,
        session: AsyncSession,
        *,
        checkout_id: uuid.UUID,
        user_id: uuid.UUID,
        expected_amount_inr: Decimal | None,
        currency: str,
        explicit_user_confirmation: bool,
        confirmation_actor: str,
    ) -> CheckoutSession:
        checkout = await session.get(CheckoutSession, checkout_id)
        if checkout is None:
            raise AppError(
                f"Checkout session '{checkout_id}' not found.",
                error_code="CHECKOUT_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if checkout.user_id != user_id:
            raise AppError(
                "User does not own the requested checkout session.",
                error_code="PAYMENT_OWNERSHIP_DENIED",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        if not explicit_user_confirmation or confirmation_actor != "USER":
            await self._audit(
                session,
                actor_type=confirmation_actor
                if confirmation_actor in {"USER", "AGENT", "SYSTEM", "MERCHANT", "ADMIN"}
                else "SYSTEM",
                actor_id=str(user_id),
                action="UPI_PAYMENT_GUARDRAIL_BLOCKED",
                resource_type="CHECKOUT_SESSION",
                resource_id=str(checkout_id),
                metadata={
                    "explicit_user_confirmation": explicit_user_confirmation,
                    "confirmation_actor": confirmation_actor,
                },
            )
            await session.flush()
            raise GuardrailViolationError(
                "Explicit USER confirmation is required before initiating UPI payment. "
                "LLM agents cannot initiate or authorize payments.",
                details={
                    "checkout_id": str(checkout_id),
                    "confirmation_actor": confirmation_actor,
                },
            )
        if currency.upper() != "INR":
            raise AppError(
                f"Unsupported currency '{currency}'. Native UPI payments support INR only.",
                error_code="INVALID_CURRENCY",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        if expected_amount_inr is not None and quantize_inr(expected_amount_inr) != quantize_inr(
            checkout.total_amount
        ):
            raise AppError(
                f"Requested amount ₹{quantize_inr(expected_amount_inr)} does not match locked "
                f"checkout snapshot ₹{quantize_inr(checkout.total_amount)}.",
                error_code="PAYMENT_AMOUNT_MISMATCH",
                status_code=status.HTTP_409_CONFLICT,
            )
        if checkout.expires_at <= utc_now() and checkout.status == "AWAITING_CONFIRMATION":
            raise AppError(
                "Checkout snapshot has expired; revalidate cart before initiating UPI payment.",
                error_code="CHECKOUT_EXPIRED",
                status_code=status.HTTP_409_CONFLICT,
            )
        if checkout.status not in {"AWAITING_CONFIRMATION", "CONFIRMED", "PAYMENT_PENDING"}:
            raise AppError(
                f"Cannot initiate UPI payment while checkout is in status '{checkout.status}'.",
                error_code="CHECKOUT_INVALID_STATE",
                status_code=status.HTTP_409_CONFLICT,
            )
        return checkout

    # -----------------------------------------------------------------------
    # 1. Provider Discovery & Health
    # -----------------------------------------------------------------------

    async def list_providers(self) -> PaymentProvidersListResponse:
        caps = await self.registry.list_capabilities()
        return PaymentProvidersListResponse(
            default_provider=self._settings.payment_default_provider,
            auto_order_payment_auth_enabled=self._settings.auto_order_payment_auth_enabled,
            upi_autopay_enabled=self._settings.upi_autopay_enabled,
            sandbox_only_enforced=True,
            providers=caps,
        )

    # -----------------------------------------------------------------------
    # 2. UPI Intent Initiation
    # -----------------------------------------------------------------------

    async def initiate_upi_intent(
        self,
        session: AsyncSession,
        req: UpiIntentCreateRequest,
    ) -> UpiPaymentInitiationResponse:
        self._validate_no_pci_or_pin(req.has_prohibited_sensitive_fields())

        # Idempotent replay check before calling external/sandbox provider
        existing = (
            await session.execute(
                select(Payment).where(Payment.idempotency_key == req.idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.user_id != req.user_id:
                raise AppError(
                    "Payment idempotency key belongs to another user.",
                    error_code="PAYMENT_OWNERSHIP_DENIED",
                    status_code=status.HTTP_403_FORBIDDEN,
                )
            prov = self.registry.resolve_from_db_code(existing.provider)
            return UpiPaymentInitiationResponse(
                payment_id=existing.id,
                payment_reference=existing.transaction_reference or str(existing.id),
                provider=prov.provider_id,
                provider_order_id=existing.razorpay_order_id,
                provider_payment_id=existing.provider_payment_id,
                checkout_id=existing.checkout_session_id or req.checkout_id,
                upi_flow="UPI_INTENT",
                upi_app=existing.upi_app,
                upi_vpa_masked=existing.upi_vpa_masked,
                intent_uri=existing.intent_uri,
                payment_link=(existing.metadata_json or {}).get("payment_link"),
                status=existing.status,
                amount_inr=existing.amount,
                currency=existing.currency,
                expires_at=existing.expires_at,
                idempotent_replay=True,
                is_sandbox=prov.is_sandbox,
                sandbox_disclosure=prov.capabilities().mode_disclosure,
            )

        checkout = await self._require_checkout_for_upi(
            session,
            checkout_id=req.checkout_id,
            user_id=req.user_id,
            expected_amount_inr=req.expected_amount_inr,
            currency=req.currency,
            explicit_user_confirmation=req.explicit_user_confirmation,
            confirmation_actor=req.confirmation_actor,
        )

        provider = self.registry.get(req.provider)
        payment_ref = f"UPI-INT-{uuid.uuid4().hex[:12].upper()}"

        try:
            prov_res = await self.registry.execute_with_retry(
                lambda: provider.create_upi_intent(
                    payment_reference=payment_ref,
                    amount_inr=checkout.total_amount,
                    upi_app=req.upi_app,
                    expiry_minutes=self._settings.upi_intent_expiry_minutes,
                    return_url=req.return_url,
                    faults=req.simulation,
                )
            )
        except PaymentProviderUnavailableError as exc:
            raise AppError(
                str(exc),
                error_code="PAYMENT_PROVIDER_TIMEOUT"
                if exc.timed_out
                else "PAYMENT_PROVIDER_UNAVAILABLE",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT
                if exc.timed_out
                else status.HTTP_503_SERVICE_UNAVAILABLE,
                details={"provider": provider.provider_id},
            ) from exc

        payment = Payment(
            order_id=None,
            checkout_session_id=checkout.id,
            user_id=req.user_id,
            provider=prov_res.db_provider_code,
            payment_method="UPI",
            upi_flow="UPI_INTENT",
            upi_app=req.upi_app,
            intent_uri=prov_res.intent_uri,
            expires_at=prov_res.expires_at,
            razorpay_order_id=prov_res.provider_order_id,
            provider_payment_id=prov_res.provider_payment_id,
            transaction_reference=payment_ref,
            idempotency_key=req.idempotency_key,
            amount=checkout.total_amount,
            currency="INR",
            status="PENDING",
            metadata_json={
                **prov_res.raw_metadata,
                "provider_id": prov_res.provider_id,
                "payment_link": prov_res.payment_link,
            },
        )
        session.add(payment)
        await session.flush()

        session.add(
            PaymentTransaction(
                payment_id=payment.id,
                transaction_type="AUTHORIZE",
                transaction_reference=f"TXN-{payment_ref}",
                provider_transaction_id=prov_res.provider_payment_id,
                idempotency_key=f"txn:{req.idempotency_key}",
                amount=checkout.total_amount,
                currency="INR",
                status="PENDING",
                redacted_response_json=redact_sensitive_payload(prov_res.raw_metadata),
            )
        )

        # Transition checkout to PAYMENT_PENDING atomically
        checkout.status = "PAYMENT_PENDING"
        checkout.payment_reference = payment_ref
        checkout.payment_status = "PENDING"
        checkout.confirmed_at = checkout.confirmed_at or utc_now()

        await self._append_ledger(
            session,
            payment=payment,
            event_type="UPI_INTENT_INITIATED",
            from_status="CREATED",
            to_status="PENDING",
            amount=payment.amount,
            actor_type="USER",
            actor_id=str(req.user_id),
            idempotency_key=f"ledg:init:{payment.id}",
            metadata={
                "upi_app": req.upi_app,
                "provider_id": prov_res.provider_id,
                "expires_at": prov_res.expires_at.isoformat(),
            },
        )
        await self._audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="UPI_INTENT_INITIATED",
            resource_type="PAYMENT",
            resource_id=payment_ref,
            metadata={
                "provider": prov_res.provider_id,
                "amount_inr": str(payment.amount),
                "upi_app": req.upi_app,
            },
        )
        await session.flush()

        return UpiPaymentInitiationResponse(
            payment_id=payment.id,
            payment_reference=payment_ref,
            provider=prov_res.provider_id,
            provider_order_id=prov_res.provider_order_id,
            provider_payment_id=prov_res.provider_payment_id,
            checkout_id=checkout.id,
            upi_flow="UPI_INTENT",
            upi_app=req.upi_app,
            intent_uri=prov_res.intent_uri,
            payment_link=prov_res.payment_link,
            status=payment.status,
            amount_inr=payment.amount,
            currency=payment.currency,
            expires_at=payment.expires_at,
            idempotent_replay=False,
            is_sandbox=prov_res.is_sandbox,
            sandbox_disclosure=provider.capabilities().mode_disclosure,
        )

    # -----------------------------------------------------------------------
    # 3. UPI Collect Initiation
    # -----------------------------------------------------------------------

    async def initiate_upi_collect(
        self,
        session: AsyncSession,
        req: UpiCollectCreateRequest,
    ) -> UpiPaymentInitiationResponse:
        self._validate_no_pci_or_pin(req.has_prohibited_sensitive_fields())

        candidate_vpa = req.vpa.strip().lower()
        if not _UPI_VPA_RE.match(candidate_vpa):
            raise AppError(
                f"Invalid UPI VPA format '{req.vpa}'. Expected format like 'name@bankhandle'.",
                error_code="INVALID_UPI_VPA",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        vpa_masked = mask_upi_vpa(candidate_vpa)

        existing = (
            await session.execute(
                select(Payment).where(Payment.idempotency_key == req.idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.user_id != req.user_id:
                raise AppError(
                    "Payment idempotency key belongs to another user.",
                    error_code="PAYMENT_OWNERSHIP_DENIED",
                    status_code=status.HTTP_403_FORBIDDEN,
                )
            prov = self.registry.resolve_from_db_code(existing.provider)
            return UpiPaymentInitiationResponse(
                payment_id=existing.id,
                payment_reference=existing.transaction_reference or str(existing.id),
                provider=prov.provider_id,
                provider_order_id=existing.razorpay_order_id,
                provider_payment_id=existing.provider_payment_id,
                checkout_id=existing.checkout_session_id or req.checkout_id,
                upi_flow="UPI_COLLECT",
                upi_vpa_masked=existing.upi_vpa_masked,
                status=existing.status,
                amount_inr=existing.amount,
                currency=existing.currency,
                expires_at=existing.expires_at,
                idempotent_replay=True,
                is_sandbox=prov.is_sandbox,
                sandbox_disclosure=prov.capabilities().mode_disclosure,
            )

        checkout = await self._require_checkout_for_upi(
            session,
            checkout_id=req.checkout_id,
            user_id=req.user_id,
            expected_amount_inr=req.expected_amount_inr,
            currency=req.currency,
            explicit_user_confirmation=req.explicit_user_confirmation,
            confirmation_actor=req.confirmation_actor,
        )
        provider = self.registry.get(req.provider)
        payment_ref = f"UPI-COL-{uuid.uuid4().hex[:12].upper()}"

        try:
            prov_res = await self.registry.execute_with_retry(
                lambda: provider.create_upi_collect(
                    payment_reference=payment_ref,
                    amount_inr=checkout.total_amount,
                    vpa_masked=vpa_masked,
                    expiry_minutes=self._settings.upi_collect_expiry_minutes,
                    faults=req.simulation,
                )
            )
        except PaymentProviderUnavailableError as exc:
            raise AppError(
                str(exc),
                error_code="PAYMENT_PROVIDER_TIMEOUT"
                if exc.timed_out
                else "PAYMENT_PROVIDER_UNAVAILABLE",
                status_code=status.HTTP_504_GATEWAY_TIMEOUT
                if exc.timed_out
                else status.HTTP_503_SERVICE_UNAVAILABLE,
                details={"provider": provider.provider_id},
            ) from exc

        payment = Payment(
            order_id=None,
            checkout_session_id=checkout.id,
            user_id=req.user_id,
            provider=prov_res.db_provider_code,
            payment_method="UPI",
            upi_flow="UPI_COLLECT",
            upi_vpa_masked=vpa_masked,
            expires_at=prov_res.expires_at,
            razorpay_order_id=prov_res.provider_order_id,
            provider_payment_id=prov_res.provider_payment_id,
            transaction_reference=payment_ref,
            idempotency_key=req.idempotency_key,
            amount=checkout.total_amount,
            currency="INR",
            status="PENDING",
            metadata_json={
                **prov_res.raw_metadata,
                "provider_id": prov_res.provider_id,
            },
        )
        session.add(payment)
        await session.flush()

        session.add(
            PaymentTransaction(
                payment_id=payment.id,
                transaction_type="AUTHORIZE",
                transaction_reference=f"TXN-{payment_ref}",
                provider_transaction_id=prov_res.provider_payment_id,
                idempotency_key=f"txn:{req.idempotency_key}",
                amount=checkout.total_amount,
                currency="INR",
                status="PENDING",
                redacted_response_json=redact_sensitive_payload(prov_res.raw_metadata),
            )
        )

        checkout.status = "PAYMENT_PENDING"
        checkout.payment_reference = payment_ref
        checkout.payment_status = "PENDING"
        checkout.confirmed_at = checkout.confirmed_at or utc_now()

        await self._append_ledger(
            session,
            payment=payment,
            event_type="UPI_COLLECT_INITIATED",
            from_status="CREATED",
            to_status="PENDING",
            amount=payment.amount,
            actor_type="USER",
            actor_id=str(req.user_id),
            idempotency_key=f"ledg:collect:{payment.id}",
            metadata={"vpa_masked": vpa_masked, "expires_at": prov_res.expires_at.isoformat()},
        )
        await session.flush()

        return UpiPaymentInitiationResponse(
            payment_id=payment.id,
            payment_reference=payment_ref,
            provider=prov_res.provider_id,
            provider_order_id=prov_res.provider_order_id,
            provider_payment_id=prov_res.provider_payment_id,
            checkout_id=checkout.id,
            upi_flow="UPI_COLLECT",
            upi_vpa_masked=vpa_masked,
            status=payment.status,
            amount_inr=payment.amount,
            currency=payment.currency,
            expires_at=payment.expires_at,
            idempotent_replay=False,
            is_sandbox=prov_res.is_sandbox,
            sandbox_disclosure=provider.capabilities().mode_disclosure,
        )

    # -----------------------------------------------------------------------
    # 4. Return / Deep-Link Verification & Server-Side Receipt
    # -----------------------------------------------------------------------

    async def _load_owned_payment(
        self,
        session: AsyncSession,
        payment_reference: str,
        user_id: uuid.UUID,
    ) -> Payment:
        payment = (
            await session.execute(
                select(Payment).where(Payment.transaction_reference == payment_reference)
            )
        ).scalar_one_or_none()
        if payment is None:
            raise AppError(
                f"Payment '{payment_reference}' not found.",
                error_code="PAYMENT_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if payment.user_id != user_id:
            raise AppError(
                "User does not own the requested payment record.",
                error_code="PAYMENT_OWNERSHIP_DENIED",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        return payment

    async def _sync_expiry_if_needed(self, session: AsyncSession, payment: Payment) -> None:
        if (
            payment.status in {"INITIATED", "PENDING"}
            and payment.expires_at is not None
            and payment.expires_at <= utc_now()
        ):
            prev = payment.status
            payment.status = "EXPIRED"
            payment.failure_code = "UPI_REQUEST_EXPIRED"
            payment.failure_reason = "UPI payment window expired before provider confirmation."
            if payment.checkout_session_id:
                chk = await session.get(CheckoutSession, payment.checkout_session_id)
                if chk and chk.status == "PAYMENT_PENDING":
                    chk.payment_status = "EXPIRED"
                    chk.status = "EXPIRED"
            await self._append_ledger(
                session,
                payment=payment,
                event_type="PAYMENT_EXPIRED",
                from_status=prev,
                to_status="EXPIRED",
                amount=payment.amount,
                actor_type="SYSTEM",
                actor_id="expiry_checker",
                idempotency_key=f"ledg:expired:{payment.id}",
                metadata={"expired_at": utc_now().isoformat()},
            )

    async def handle_upi_return(
        self,
        session: AsyncSession,
        *,
        payment_reference: str,
        req: UpiReturnRequest,
    ) -> UpiReturnResponse:
        """Handle UPI app deep-link/return without EVER trusting client-claimed success."""
        payment = await self._load_owned_payment(session, payment_reference, req.user_id)
        await self._sync_expiry_if_needed(session, payment)
        provider = self.registry.resolve_from_db_code(payment.provider)
        prov_status = await provider.get_payment_status(
            provider_payment_id=payment.provider_payment_id or payment_reference,
            current_local_status=payment.status,
            amount_inr=payment.amount,
            expires_at=payment.expires_at,
        )
        await self._append_ledger(
            session,
            payment=payment,
            event_type="UPI_CLIENT_RETURN_CHECKED",
            from_status=payment.status,
            to_status=payment.status,
            amount=payment.amount,
            actor_type="USER",
            actor_id=str(req.user_id),
            idempotency_key=f"ledg:return:{payment.id}:{uuid.uuid4().hex[:8]}",
            metadata={
                "client_reported_status": req.client_reported_status,
                "verified_provider_status": prov_status.status,
                "client_redirect_trusted": False,
            },
        )
        await session.flush()
        return UpiReturnResponse(
            payment_reference=payment_reference,
            client_reported_status=req.client_reported_status,
            client_redirect_trusted=False,
            verified_provider_status=prov_status.status,
            internal_payment_status=payment.status,
            order_id=payment.order_id,
            verification_source="SERVER_PROVIDER_POLL",
            message=(
                "Client redirect ignored as proof of payment. Verified server-side status is "
                f"'{payment.status}'. Final capture requires authenticated provider webhook."
            ),
        )

    async def get_payment_receipt(
        self,
        session: AsyncSession,
        *,
        payment_reference: str,
        user_id: uuid.UUID,
    ) -> PaymentReceiptResponse:
        payment = await self._load_owned_payment(session, payment_reference, user_id)
        await self._sync_expiry_if_needed(session, payment)
        await session.flush()

        order = await session.get(Order, payment.order_id) if payment.order_id else None
        refunds = (
            (
                await session.execute(
                    select(Refund)
                    .where(Refund.payment_id == payment.id)
                    .order_by(Refund.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        ledger = (
            (
                await session.execute(
                    select(PaymentLedgerEvent)
                    .where(PaymentLedgerEvent.payment_id == payment.id)
                    .order_by(PaymentLedgerEvent.occurred_at.asc())
                )
            )
            .scalars()
            .all()
        )

        refunded_total = quantize_inr(
            sum(
                (r.amount for r in refunds if r.status == "SUCCEEDED"),
                Decimal("0.00"),
            )
        )
        remaining = (
            quantize_inr(max(payment.amount - refunded_total, Decimal("0.00")))
            if payment.status in {"CAPTURED", "PARTIALLY_REFUNDED"}
            else Decimal("0.00")
        )
        provider = self.registry.resolve_from_db_code(payment.provider)
        return PaymentReceiptResponse(
            payment_id=payment.id,
            payment_reference=payment.transaction_reference or str(payment.id),
            provider=provider.provider_id,
            provider_order_id=payment.razorpay_order_id,
            provider_payment_id=payment.provider_payment_id,
            checkout_session_id=payment.checkout_session_id,
            order_id=payment.order_id,
            order_number=order.order_number if order else None,
            payment_method=payment.payment_method,
            upi_flow=payment.upi_flow,
            upi_app=payment.upi_app,
            upi_vpa_masked=payment.upi_vpa_masked,
            intent_uri=payment.intent_uri,
            status=payment.status,
            amount_inr=payment.amount,
            currency=payment.currency,
            captured_at=payment.captured_at,
            expires_at=payment.expires_at,
            failure_code=payment.failure_code,
            failure_reason=payment.failure_reason,
            is_sandbox=provider.is_sandbox,
            sandbox_disclosure=provider.capabilities().mode_disclosure,
            refunded_total_inr=refunded_total,
            refundable_remaining_inr=remaining,
            refunds=[UpiRefundRead.model_validate(r) for r in refunds],
            ledger_events=[PaymentLedgerEventRead.model_validate(e) for e in ledger],
        )

    # -----------------------------------------------------------------------
    # 5. Authenticated Provider Webhook Reconciliation
    # -----------------------------------------------------------------------

    async def process_provider_webhook(
        self,
        session: AsyncSession,
        *,
        provider_id: PaymentProviderId,
        raw_body: bytes,
        signature: str | None,
    ) -> ProviderWebhookResponse:
        provider = self.registry.get(provider_id)

        try:
            payload = ProviderWebhookPayload.model_validate(json.loads(raw_body.decode("utf-8")))
        except Exception as exc:
            raise AppError(
                f"Malformed provider webhook payload: {exc}",
                error_code="INVALID_WEBHOOK_PAYLOAD",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            ) from exc

        # 1. Server-side cryptographic HMAC-SHA256 signature verification
        if not provider.verify_webhook_signature(raw_body, signature):
            await self._audit(
                session,
                actor_type="SYSTEM",
                actor_id=provider_id,
                action="PAYMENT_WEBHOOK_SIGNATURE_REJECTED",
                resource_type="PAYMENT_WEBHOOK",
                resource_id=payload.event_id,
                metadata={"payment_reference": payload.payment_reference},
            )
            await session.flush()
            raise AppError(
                "Webhook HMAC-SHA256 signature verification failed.",
                error_code="INVALID_WEBHOOK_SIGNATURE",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )

        # 2. Idempotent duplicate event check
        existing_wh = (
            await session.execute(
                select(PaymentWebhook).where(PaymentWebhook.event_id == payload.event_id)
            )
        ).scalar_one_or_none()
        if existing_wh is not None:
            pay = (
                await session.get(Payment, existing_wh.payment_id)
                if existing_wh.payment_id
                else None
            )
            order = await session.get(Order, pay.order_id) if (pay and pay.order_id) else None
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                signature_verified=True,
                duplicate_event=True,
                payment_reference=payload.payment_reference,
                payment_status=pay.status if pay else None,
                order_id=order.id if order else None,
                order_number=order.order_number if order else None,
                message="Duplicate webhook event_id safely ignored (idempotent).",
            )

        payment = (
            await session.execute(
                select(Payment)
                .where(Payment.transaction_reference == payload.payment_reference)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if payment is None:
            raise AppError(
                f"Payment '{payload.payment_reference}' not found for webhook.",
                error_code="PAYMENT_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        # Handle refund webhooks separately
        if payload.event_type in {"refund.succeeded", "refund.failed"}:
            return await self._handle_refund_webhook(
                session,
                provider_id=provider_id,
                provider_db_code=provider.db_provider_code,
                payment=payment,
                payload=payload,
            )

        # 3. Currency & Amount reconciliation against Payment & CheckoutSnapshot!
        expected_amount = quantize_inr(payment.amount)
        if payment.checkout_session_id:
            chk = await session.get(CheckoutSession, payment.checkout_session_id)
            if chk is not None:
                expected_amount = quantize_inr(chk.total_amount)

        if payload.currency.upper() != payment.currency.upper():
            wh = PaymentWebhook(
                provider=provider.db_provider_code,
                event_id=payload.event_id,
                event_type=payload.event_type,
                payment_id=payment.id,
                processing_status="FAILED",
                signature_verified=True,
                payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                error_message=(
                    f"Currency mismatch: expected {payment.currency}, got {payload.currency}."
                ),
                processed_at=utc_now(),
            )
            session.add(wh)
            await self._append_ledger(
                session,
                payment=payment,
                event_type="WEBHOOK_CURRENCY_MISMATCH",
                from_status=payment.status,
                to_status=payment.status,
                amount=payload.amount_inr,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:cur:{payload.event_id}",
                metadata={"reported_currency": payload.currency},
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="FAILED",
                signature_verified=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                message=(
                    f"Currency mismatch rejected: expected {payment.currency}, "
                    f"received {payload.currency}."
                ),
            )

        if quantize_inr(payload.amount_inr) != expected_amount:
            wh = PaymentWebhook(
                provider=provider.db_provider_code,
                event_id=payload.event_id,
                event_type=payload.event_type,
                payment_id=payment.id,
                processing_status="FAILED",
                signature_verified=True,
                payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                error_message=(
                    f"Amount mismatch: expected ₹{expected_amount}, "
                    f"received ₹{quantize_inr(payload.amount_inr)}."
                ),
                processed_at=utc_now(),
            )
            session.add(wh)
            await self._append_ledger(
                session,
                payment=payment,
                event_type="WEBHOOK_AMOUNT_MISMATCH",
                from_status=payment.status,
                to_status=payment.status,
                amount=payload.amount_inr,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:amt:{payload.event_id}",
                metadata={
                    "expected_inr": str(expected_amount),
                    "reported_inr": str(quantize_inr(payload.amount_inr)),
                },
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="FAILED",
                signature_verified=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                message=(
                    f"Amount mismatch rejected: expected ₹{expected_amount}, "
                    f"received ₹{quantize_inr(payload.amount_inr)}."
                ),
            )

        # 4. Out-of-order & contradictory callback guards
        prev_status = payment.status
        if payload.event_type == "payment.pending":
            is_ooo = prev_status in _TERMINAL_PAYMENT_STATUSES
            session.add(
                PaymentWebhook(
                    provider=provider.db_provider_code,
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    payment_id=payment.id,
                    processing_status="IGNORED" if is_ooo else "PROCESSED",
                    signature_verified=True,
                    payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                    processed_at=utc_now(),
                )
            )
            await self._append_ledger(
                session,
                payment=payment,
                event_type="OUT_OF_ORDER_CALLBACK_IGNORED" if is_ooo else "PAYMENT_PENDING",
                from_status=prev_status,
                to_status=prev_status,
                amount=payment.amount,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:wh:{payload.event_id}",
                metadata={"event_type": payload.event_type},
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED" if is_ooo else "PROCESSED",
                signature_verified=True,
                out_of_order_or_contradictory=is_ooo,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                order_id=payment.order_id,
                message=(
                    f"Out-of-order pending callback ignored (payment already '{prev_status}')."
                    if is_ooo
                    else "Verified pending payment state recorded."
                ),
            )

        if payload.event_type in {"payment.failed", "payment.expired", "payment.cancelled"}:
            if prev_status in {"CAPTURED", "PARTIALLY_REFUNDED", "REFUNDED"}:
                session.add(
                    PaymentWebhook(
                        provider=provider.db_provider_code,
                        event_id=payload.event_id,
                        event_type=payload.event_type,
                        payment_id=payment.id,
                        processing_status="IGNORED",
                        signature_verified=True,
                        payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                        processed_at=utc_now(),
                    )
                )
                await self._append_ledger(
                    session,
                    payment=payment,
                    event_type="CONTRADICTORY_CALLBACK_IGNORED",
                    from_status=prev_status,
                    to_status=prev_status,
                    amount=payment.amount,
                    actor_type="SYSTEM",
                    actor_id=provider_id,
                    idempotency_key=f"ledg:wh:{payload.event_id}",
                    metadata={"ignored_event_type": payload.event_type},
                )
                await session.flush()
                return ProviderWebhookResponse(
                    provider=provider_id,
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    processing_status="IGNORED",
                    signature_verified=True,
                    out_of_order_or_contradictory=True,
                    payment_reference=payload.payment_reference,
                    payment_status=payment.status,
                    order_id=payment.order_id,
                    message=(
                        f"Contradictory '{payload.event_type}' ignored; payment is already "
                        f"'{prev_status}'."
                    ),
                )

            target_status = {
                "payment.failed": "FAILED",
                "payment.expired": "EXPIRED",
                "payment.cancelled": "CANCELLED",
            }[payload.event_type]

            if payload.event_type == "payment.failed" and payment.checkout_session_id:
                # Delegate to Step 5 deterministic checkout failure handler (releases stock)
                sbx_sig = self._checkout_service.payment_adapter.compute_webhook_signature(
                    payload.event_id, payload.payment_reference, "payment.failed"
                )
                await self._checkout_service.process_sandbox_webhook(
                    session,
                    SandboxWebhookRequest(
                        event_id=payload.event_id,
                        event_type="payment.failed",
                        payment_reference=payload.payment_reference,
                        signature=sbx_sig,
                        failure_reason=payload.failure_reason or "UPI payment declined",
                    ),
                )
                await session.refresh(payment)
            else:
                payment.status = target_status
                payment.failure_code = payload.failure_code or target_status
                payment.failure_reason = (
                    payload.failure_reason or f"UPI payment {target_status.lower()}"
                )
                if payment.checkout_session_id:
                    chk = await session.get(CheckoutSession, payment.checkout_session_id)
                    if chk and chk.status == "PAYMENT_PENDING":
                        chk.payment_status = target_status
                        chk.status = "EXPIRED" if target_status == "EXPIRED" else "CANCELLED"
                session.add(
                    PaymentWebhook(
                        provider=provider.db_provider_code,
                        event_id=payload.event_id,
                        event_type=payload.event_type,
                        payment_id=payment.id,
                        processing_status="PROCESSED",
                        signature_verified=True,
                        payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                        processed_at=utc_now(),
                    )
                )

            await self._append_ledger(
                session,
                payment=payment,
                event_type=f"PAYMENT_{target_status}",
                from_status=prev_status,
                to_status=payment.status,
                amount=payment.amount,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:wh:{payload.event_id}",
                metadata={"failure_reason": payment.failure_reason},
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="PROCESSED",
                signature_verified=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                message=f"Payment transitioned to '{payment.status}'.",
            )

        # payload.event_type == "payment.captured"
        if prev_status in {"EXPIRED", "CANCELLED"}:
            session.add(
                PaymentWebhook(
                    provider=provider.db_provider_code,
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    payment_id=payment.id,
                    processing_status="IGNORED",
                    signature_verified=True,
                    payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                    error_message=f"Late capture conflict on '{prev_status}' payment.",
                    processed_at=utc_now(),
                )
            )
            await self._append_ledger(
                session,
                payment=payment,
                event_type="LATE_CAPTURE_CONFLICT",
                from_status=prev_status,
                to_status=prev_status,
                amount=payment.amount,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:wh:{payload.event_id}",
                metadata={"requires_finance_review": True},
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                signature_verified=True,
                out_of_order_or_contradictory=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                message=(
                    f"Late capture on '{prev_status}' payment flagged as conflict; "
                    "no duplicate/invalid order created."
                ),
            )

        if prev_status in {"CAPTURED", "PARTIALLY_REFUNDED", "REFUNDED"}:
            order = await session.get(Order, payment.order_id) if payment.order_id else None
            session.add(
                PaymentWebhook(
                    provider=provider.db_provider_code,
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    payment_id=payment.id,
                    processing_status="IGNORED",
                    signature_verified=True,
                    payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                    processed_at=utc_now(),
                )
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                signature_verified=True,
                duplicate_event=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                order_id=order.id if order else None,
                order_number=order.order_number if order else None,
                message="Payment already captured; duplicate capture callback ignored.",
            )

        # Delegate verified capture to Step 5/9 deterministic checkout order materializer
        sbx_sig = self._checkout_service.payment_adapter.compute_webhook_signature(
            payload.event_id, payload.payment_reference, "payment.captured"
        )
        chk_res = await self._checkout_service.process_sandbox_webhook(
            session,
            SandboxWebhookRequest(
                event_id=payload.event_id,
                event_type="payment.captured",
                payment_reference=payload.payment_reference,
                signature=sbx_sig,
            ),
        )
        await session.refresh(payment)
        await self._append_ledger(
            session,
            payment=payment,
            event_type="PAYMENT_CAPTURED",
            from_status=prev_status,
            to_status=payment.status,
            amount=payment.amount,
            actor_type="SYSTEM",
            actor_id=provider_id,
            idempotency_key=f"ledg:wh:{payload.event_id}",
            metadata={
                "order_id": str(chk_res.order_id) if chk_res.order_id else None,
                "order_number": chk_res.order_number,
            },
        )
        await session.flush()
        return ProviderWebhookResponse(
            provider=provider_id,
            event_id=payload.event_id,
            event_type=payload.event_type,
            processing_status="PROCESSED",
            signature_verified=True,
            duplicate_event=chk_res.duplicate_event,
            payment_reference=payload.payment_reference,
            payment_status=payment.status,
            order_id=chk_res.order_id,
            order_number=chk_res.order_number,
            message="Authenticated webhook verified; payment captured and order confirmed.",
        )

    async def _handle_refund_webhook(
        self,
        session: AsyncSession,
        *,
        provider_id: PaymentProviderId,
        provider_db_code: str,
        payment: Payment,
        payload: ProviderWebhookPayload,
    ) -> ProviderWebhookResponse:
        if not payload.provider_refund_id:
            raise AppError(
                "provider_refund_id is required for refund webhooks.",
                error_code="INVALID_WEBHOOK_PAYLOAD",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        refund = (
            await session.execute(
                select(Refund)
                .where(
                    Refund.provider_refund_id == payload.provider_refund_id,
                    Refund.payment_id == payment.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if refund is None:
            raise AppError(
                f"Refund '{payload.provider_refund_id}' not found on payment.",
                error_code="REFUND_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if quantize_inr(payload.amount_inr) != quantize_inr(refund.amount):
            raise AppError(
                "Refund webhook amount does not match initiated refund record.",
                error_code="REFUND_AMOUNT_MISMATCH",
                status_code=status.HTTP_409_CONFLICT,
            )

        prev_rf_status = refund.status
        if prev_rf_status in {"SUCCEEDED", "FAILED"}:
            session.add(
                PaymentWebhook(
                    provider=provider_db_code,
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    payment_id=payment.id,
                    processing_status="IGNORED",
                    signature_verified=True,
                    payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                    processed_at=utc_now(),
                )
            )
            await session.flush()
            return ProviderWebhookResponse(
                provider=provider_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                signature_verified=True,
                duplicate_event=True,
                payment_reference=payload.payment_reference,
                payment_status=payment.status,
                refund_id=refund.id,
                refund_status=refund.status,
                message="Refund already finalized; duplicate webhook ignored.",
            )

        if payload.event_type == "refund.succeeded":
            refund.status = "SUCCEEDED"
            refund.processed_at = utc_now()
            all_refunds = (
                (await session.execute(select(Refund).where(Refund.payment_id == payment.id)))
                .scalars()
                .all()
            )
            succeeded_total = quantize_inr(
                sum((r.amount for r in all_refunds if r.status == "SUCCEEDED"), Decimal("0.00"))
            )
            prev_pay_status = payment.status
            payment.status = (
                "REFUNDED"
                if succeeded_total >= quantize_inr(payment.amount)
                else "PARTIALLY_REFUNDED"
            )
            await self._append_ledger(
                session,
                payment=payment,
                event_type="REFUND_SUCCEEDED",
                from_status=prev_pay_status,
                to_status=payment.status,
                amount=refund.amount,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:rfwh:{payload.event_id}",
                metadata={
                    "refund_id": str(refund.id),
                    "provider_refund_id": refund.provider_refund_id,
                },
            )
        else:
            refund.status = "FAILED"
            refund.processed_at = utc_now()
            await self._append_ledger(
                session,
                payment=payment,
                event_type="REFUND_FAILED",
                from_status=payment.status,
                to_status=payment.status,
                amount=refund.amount,
                actor_type="SYSTEM",
                actor_id=provider_id,
                idempotency_key=f"ledg:rfwh:{payload.event_id}",
                metadata={"refund_id": str(refund.id), "reason": payload.failure_reason},
            )

        session.add(
            PaymentWebhook(
                provider=provider_db_code,
                event_id=payload.event_id,
                event_type=payload.event_type,
                payment_id=payment.id,
                processing_status="PROCESSED",
                signature_verified=True,
                payload=redact_sensitive_payload(payload.model_dump(mode="json")),
                processed_at=utc_now(),
            )
        )
        await session.flush()
        return ProviderWebhookResponse(
            provider=provider_id,
            event_id=payload.event_id,
            event_type=payload.event_type,
            processing_status="PROCESSED",
            signature_verified=True,
            payment_reference=payload.payment_reference,
            payment_status=payment.status,
            order_id=payment.order_id,
            refund_id=refund.id,
            refund_status=refund.status,
            message=f"Verified refund webhook reconciled ({refund.status}).",
        )

    # -----------------------------------------------------------------------
    # 6. Provider-Backed Full & Partial Refunds
    # -----------------------------------------------------------------------

    async def initiate_upi_refund(
        self,
        session: AsyncSession,
        *,
        payment_reference: str,
        req: UpiRefundCreateRequest,
    ) -> UpiRefundRead:
        payment = await self._load_owned_payment(session, payment_reference, req.user_id)

        existing = (
            await session.execute(
                select(Refund).where(Refund.idempotency_key == req.idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return UpiRefundRead.model_validate(existing)

        if payment.status not in {"CAPTURED", "PARTIALLY_REFUNDED"} or payment.order_id is None:
            raise AppError(
                f"Refunds require a CAPTURED payment with a confirmed order "
                f"(current status: '{payment.status}').",
                error_code="REFUND_NOT_ELIGIBLE",
                status_code=status.HTTP_409_CONFLICT,
            )

        prior_refunds = (
            (await session.execute(select(Refund).where(Refund.payment_id == payment.id)))
            .scalars()
            .all()
        )
        committed_total = quantize_inr(
            sum(
                (
                    r.amount
                    for r in prior_refunds
                    if r.status in {"REQUESTED", "APPROVED", "INITIATED", "PROCESSING", "SUCCEEDED"}
                ),
                Decimal("0.00"),
            )
        )
        remaining = quantize_inr(payment.amount - committed_total)
        requested_amount = quantize_inr(req.amount_inr) if req.amount_inr else remaining

        if requested_amount <= Decimal("0.00") or requested_amount > remaining:
            raise AppError(
                f"Refund amount ₹{requested_amount} exceeds refundable balance ₹{remaining} "
                f"(captured ₹{payment.amount}, already refunded/in-flight ₹{committed_total}).",
                error_code="REFUND_EXCEEDS_CAPTURED_AMOUNT",
                status_code=status.HTTP_409_CONFLICT,
            )

        # Preserve Step 6 ₹5,000 human approval guardrail
        needs_human = requested_amount > self._settings.refund_auto_approve_limit_inr
        provider = self.registry.resolve_from_db_code(payment.provider)

        if needs_human:
            refund = Refund(
                payment_id=payment.id,
                order_id=payment.order_id,
                provider_refund_id=None,
                idempotency_key=req.idempotency_key,
                amount=requested_amount,
                currency="INR",
                status="REQUESTED",
                reason=req.reason,
                requires_human_approval=True,
                approval_status="PENDING_HUMAN_APPROVAL",
                escalation_reason=(
                    f"Refund ₹{requested_amount} exceeds auto-approval cap "
                    f"₹{self._settings.refund_auto_approve_limit_inr}."
                ),
            )
            session.add(refund)
            await session.flush()
            await self._append_ledger(
                session,
                payment=payment,
                event_type="REFUND_PENDING_HUMAN_APPROVAL",
                from_status=payment.status,
                to_status=payment.status,
                amount=requested_amount,
                actor_type="USER",
                actor_id=str(req.user_id),
                idempotency_key=f"ledg:rfreq:{refund.id}",
                metadata={"refund_id": str(refund.id)},
            )
            await session.flush()
            return UpiRefundRead.model_validate(refund)

        prov_rf = await provider.initiate_refund(
            provider_payment_id=payment.provider_payment_id or payment_reference,
            amount_inr=requested_amount,
            reason=req.reason,
            idempotency_key=req.idempotency_key,
        )
        # Never mark SUCCEEDED until provider webhook confirmation!
        refund = Refund(
            payment_id=payment.id,
            order_id=payment.order_id,
            provider_refund_id=prov_rf.provider_refund_id,
            idempotency_key=req.idempotency_key,
            amount=requested_amount,
            currency="INR",
            status="PROCESSING",
            reason=req.reason,
            requires_human_approval=False,
            approval_status="AUTO_APPROVED",
        )
        session.add(refund)
        await session.flush()

        await self._append_ledger(
            session,
            payment=payment,
            event_type="REFUND_INITIATED_PROCESSING",
            from_status=payment.status,
            to_status=payment.status,
            amount=requested_amount,
            actor_type="USER",
            actor_id=str(req.user_id),
            idempotency_key=f"ledg:rfinit:{refund.id}",
            metadata={"provider_refund_id": prov_rf.provider_refund_id},
        )
        await session.flush()
        return UpiRefundRead.model_validate(refund)

    # -----------------------------------------------------------------------
    # 7. Daily Settlement Report Import & Exception Reconciliation
    # -----------------------------------------------------------------------

    async def import_settlement_report(
        self,
        session: AsyncSession,
        req: SettlementImportRequest,
    ) -> SettlementBatchRead:
        existing_batch = (
            await session.execute(
                select(SettlementImportBatch)
                .options(selectinload(SettlementImportBatch.exceptions))
                .where(SettlementImportBatch.report_reference == req.report_reference)
            )
        ).scalar_one_or_none()
        if existing_batch is not None:
            return SettlementBatchRead.model_validate(existing_batch)

        provider = self.registry.get(req.provider)
        rows = list(req.rows)

        if not rows and req.auto_generate_from_sandbox:
            captured = (
                (
                    await session.execute(
                        select(Payment)
                        .where(Payment.status.in_(["CAPTURED", "PARTIALLY_REFUNDED"]))
                        .order_by(Payment.created_at.desc())
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for pay in captured:
                fee = quantize_inr(pay.amount * Decimal("0.00"))  # UPI zero-MDR baseline
                rows.append(
                    SettlementReportRowInput(
                        settlement_reference=f"STL-{pay.transaction_reference or pay.id.hex[:8]}",
                        provider_payment_id=pay.provider_payment_id,
                        payment_reference=pay.transaction_reference,
                        row_type="PAYMENT",
                        gross_amount_inr=pay.amount,
                        platform_fee_inr=fee,
                        gst_on_fee_inr=Decimal("0.00"),
                        net_amount_inr=quantize_inr(pay.amount - fee),
                        currency=pay.currency,
                        utr_number=f"UTR{uuid.uuid4().hex[:12].upper()}",
                    )
                )

        batch = SettlementImportBatch(
            provider=provider.db_provider_code,
            report_reference=req.report_reference,
            report_date=req.report_date,
            status="COMPLETED",
            total_rows=len(rows),
            simulated=provider.is_sandbox,
        )
        session.add(batch)
        await session.flush()

        seen_payment_ids: set[uuid.UUID] = set()
        matched = 0
        unmatched = 0
        short_paid = 0
        overpaid = 0
        duplicates = 0
        total_gross = Decimal("0.00")
        total_net = Decimal("0.00")

        for row in rows:
            total_gross += quantize_inr(row.gross_amount_inr)
            total_net += quantize_inr(row.net_amount_inr)

            if row.currency.upper() != "INR":
                session.add(
                    SettlementException(
                        batch_id=batch.id,
                        provider_payment_id=row.provider_payment_id,
                        settlement_reference=row.settlement_reference,
                        utr_number=row.utr_number,
                        exception_type="CURRENCY_MISMATCH",
                        expected_amount=Decimal("0.00"),
                        reported_amount=quantize_inr(row.gross_amount_inr),
                        discrepancy_amount=quantize_inr(row.gross_amount_inr),
                        currency=row.currency.upper(),
                        details_json={"reason": "Non-INR settlement row rejected."},
                    )
                )
                continue

            # Resolve internal payment by provider_payment_id or transaction_reference
            payment: Payment | None = None
            if row.provider_payment_id:
                payment = (
                    await session.execute(
                        select(Payment).where(
                            Payment.provider_payment_id == row.provider_payment_id
                        )
                    )
                ).scalar_one_or_none()
            if payment is None and row.payment_reference:
                payment = (
                    await session.execute(
                        select(Payment).where(
                            Payment.transaction_reference == row.payment_reference
                        )
                    )
                ).scalar_one_or_none()

            if payment is None:
                unmatched += 1
                session.add(
                    SettlementException(
                        batch_id=batch.id,
                        provider_payment_id=row.provider_payment_id,
                        provider_refund_id=row.provider_refund_id,
                        settlement_reference=row.settlement_reference,
                        utr_number=row.utr_number,
                        exception_type="UNMATCHED",
                        expected_amount=Decimal("0.00"),
                        reported_amount=quantize_inr(row.gross_amount_inr),
                        discrepancy_amount=quantize_inr(row.gross_amount_inr),
                        currency="INR",
                        details_json={"reason": "No internal Payment matches provider reference."},
                    )
                )
                continue

            # Duplicate check (within batch OR already settled in SettlementRecord)
            already_settled = (
                (
                    await session.execute(
                        select(SettlementRecord).where(SettlementRecord.payment_id == payment.id)
                    )
                )
                .scalars()
                .first()
            )
            if payment.id in seen_payment_ids or already_settled is not None:
                duplicates += 1
                session.add(
                    SettlementException(
                        batch_id=batch.id,
                        payment_id=payment.id,
                        order_id=payment.order_id,
                        provider_payment_id=row.provider_payment_id or payment.provider_payment_id,
                        settlement_reference=row.settlement_reference,
                        utr_number=row.utr_number,
                        exception_type="DUPLICATE",
                        expected_amount=payment.amount,
                        reported_amount=quantize_inr(row.gross_amount_inr),
                        discrepancy_amount=quantize_inr(row.gross_amount_inr),
                        currency="INR",
                        details_json={"reason": "Duplicate settlement entry for same payment."},
                    )
                )
                continue
            seen_payment_ids.add(payment.id)

            # Amount check (expected = captured amount minus succeeded refunds)
            succeeded_refunds = (
                (
                    await session.execute(
                        select(Refund).where(
                            Refund.payment_id == payment.id, Refund.status == "SUCCEEDED"
                        )
                    )
                )
                .scalars()
                .all()
            )
            refund_sum = quantize_inr(sum((r.amount for r in succeeded_refunds), Decimal("0.00")))
            expected_net_gross = quantize_inr(max(payment.amount - refund_sum, Decimal("0.00")))
            reported_gross = quantize_inr(row.gross_amount_inr)

            if reported_gross < expected_net_gross:
                short_paid += 1
                session.add(
                    SettlementException(
                        batch_id=batch.id,
                        payment_id=payment.id,
                        order_id=payment.order_id,
                        provider_payment_id=row.provider_payment_id or payment.provider_payment_id,
                        settlement_reference=row.settlement_reference,
                        utr_number=row.utr_number,
                        exception_type="SHORT_PAID",
                        expected_amount=expected_net_gross,
                        reported_amount=reported_gross,
                        discrepancy_amount=quantize_inr(expected_net_gross - reported_gross),
                        currency="INR",
                        details_json={"refunds_deducted": str(refund_sum)},
                    )
                )
                continue

            if reported_gross > expected_net_gross:
                overpaid += 1
                session.add(
                    SettlementException(
                        batch_id=batch.id,
                        payment_id=payment.id,
                        order_id=payment.order_id,
                        provider_payment_id=row.provider_payment_id or payment.provider_payment_id,
                        settlement_reference=row.settlement_reference,
                        utr_number=row.utr_number,
                        exception_type="OVERPAID",
                        expected_amount=expected_net_gross,
                        reported_amount=reported_gross,
                        discrepancy_amount=quantize_inr(reported_gross - expected_net_gross),
                        currency="INR",
                        details_json={"refunds_deducted": str(refund_sum)},
                    )
                )
                continue

            # Exact match -> write SettlementRecord(s) per merchant fulfillment group
            if payment.order_id is not None:
                fgs = (
                    (
                        await session.execute(
                            select(MerchantFulfillmentGroup).where(
                                MerchantFulfillmentGroup.order_id == payment.order_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if fgs:
                    first_merchant_id = fgs[0].merchant_id
                    session.add(
                        SettlementRecord(
                            payment_id=payment.id,
                            order_id=payment.order_id,
                            merchant_id=first_merchant_id,
                            settlement_reference=row.settlement_reference,
                            gross_amount=reported_gross,
                            platform_fee=quantize_inr(row.platform_fee_inr),
                            gst_on_fee=quantize_inr(row.gst_on_fee_inr),
                            net_settlement_amount=quantize_inr(row.net_amount_inr),
                            currency="INR",
                            status="SETTLED",
                            utr_number=row.utr_number,
                            settled_at=utc_now(),
                        )
                    )
            await self._append_ledger(
                session,
                payment=payment,
                event_type="SETTLEMENT_MATCHED",
                from_status=payment.status,
                to_status=payment.status,
                amount=reported_gross,
                actor_type="SYSTEM",
                actor_id=provider.provider_id,
                idempotency_key=f"ledg:stl:{req.report_reference}:{payment.id}",
                metadata={"utr_number": row.utr_number, "batch_ref": req.report_reference},
            )
            matched += 1

        exc_total = unmatched + short_paid + overpaid + duplicates
        batch.matched_count = matched
        batch.exception_count = exc_total
        batch.unmatched_count = unmatched
        batch.short_paid_count = short_paid
        batch.overpaid_count = overpaid
        batch.duplicate_count = duplicates
        batch.total_gross_inr = quantize_inr(total_gross)
        batch.total_net_inr = quantize_inr(total_net)
        batch.status = "COMPLETED_WITH_EXCEPTIONS" if exc_total > 0 else "COMPLETED"
        batch.summary_json = {
            "simulated": provider.is_sandbox,
            "disclosure": provider.capabilities().mode_disclosure,
        }
        await self._audit(
            session,
            actor_type="SYSTEM",
            actor_id=provider.provider_id,
            action="SETTLEMENT_BATCH_IMPORTED",
            resource_type="SETTLEMENT_BATCH",
            resource_id=str(batch.id),
            metadata={
                "report_reference": req.report_reference,
                "matched": matched,
                "exceptions": exc_total,
            },
        )
        await session.flush()

        loaded = (
            await session.execute(
                select(SettlementImportBatch)
                .options(selectinload(SettlementImportBatch.exceptions))
                .where(SettlementImportBatch.id == batch.id)
            )
        ).scalar_one()
        return SettlementBatchRead.model_validate(loaded)

    async def list_settlement_batches(
        self, session: AsyncSession, *, limit: int = 25
    ) -> list[SettlementBatchRead]:
        rows = (
            (
                await session.execute(
                    select(SettlementImportBatch)
                    .options(selectinload(SettlementImportBatch.exceptions))
                    .order_by(SettlementImportBatch.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [SettlementBatchRead.model_validate(r) for r in rows]

    async def list_settlement_exceptions(
        self, session: AsyncSession, *, batch_id: uuid.UUID | None = None, limit: int = 100
    ) -> list[SettlementExceptionRead]:
        stmt = (
            select(SettlementException).order_by(SettlementException.created_at.desc()).limit(limit)
        )
        if batch_id is not None:
            stmt = stmt.where(SettlementException.batch_id == batch_id)
        rows = (await session.execute(stmt)).scalars().all()
        return [SettlementExceptionRead.model_validate(r) for r in rows]

    # -----------------------------------------------------------------------
    # 8. UPI AutoPay Authorization Boundary (Disabled by Default)
    # -----------------------------------------------------------------------

    def get_autopay_capabilities(self) -> AutoPayCapabilitiesResponse:
        return AutoPayCapabilitiesResponse(
            upi_autopay_enabled=self._settings.upi_autopay_enabled,
            auto_order_payment_auth_enabled=self._settings.auto_order_payment_auth_enabled,
            provider_mandate_support_verified=False,
            max_per_order_cap_inr=self._settings.upi_autopay_max_per_order_inr,
            monthly_cap_inr=self._settings.upi_autopay_monthly_cap_inr,
            allowed_operations=[],
            disabled_reason=(
                "UPI AutoPay mandate creation and autonomous debits are DISABLED "
                "(`upi_autopay_enabled=False`, `auto_order_payment_auth_enabled=False`). "
                "No verified provider e-Mandate sandbox flow is active; saved VPAs and "
                "price-watch rules never constitute payment authorization."
            ),
        )

    async def create_autopay_mandate(
        self,
        session: AsyncSession,
        req: AutoPayMandateCreateRequest,
    ) -> None:
        if req.confirmation_actor != "USER" or not req.explicit_user_confirmation:
            await self._audit(
                session,
                actor_type=req.confirmation_actor
                if req.confirmation_actor in {"USER", "AGENT", "SYSTEM", "MERCHANT", "ADMIN"}
                else "SYSTEM",
                actor_id=str(req.user_id),
                action="AUTOPAY_MANDATE_GUARDRAIL_BLOCKED",
                resource_type="UPI_AUTOPAY",
                resource_id=str(req.user_id),
                metadata={"confirmation_actor": req.confirmation_actor},
            )
            await session.flush()
            raise GuardrailViolationError(
                "LLM agents and automated services cannot create UPI AutoPay mandates or "
                "authorize debits.",
                details={"confirmation_actor": req.confirmation_actor},
            )

        await self._audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="AUTOPAY_MANDATE_BLOCKED_DISABLED",
            resource_type="UPI_AUTOPAY",
            resource_id=str(req.user_id),
            metadata={"provider": req.provider},
        )
        await session.flush()
        raise AppError(
            "UPI AutoPay is disabled (`upi_autopay_enabled=False`, "
            "`auto_order_payment_auth_enabled=False`). No verified provider e-Mandate "
            "authorization flow is available; mandate fabrication is prohibited.",
            error_code="AUTOPAY_DISABLED",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    async def simulate_local_sandbox_webhook(
        self,
        session: AsyncSession,
        *,
        payment_reference: str,
        user_id: uuid.UUID,
        event_type: str,
        event_id: str | None = None,
        provider_refund_id: str | None = None,
        amount_inr: Decimal | None = None,
    ) -> ProviderWebhookResponse:
        """Server-side local-sandbox webhook signer so frontend NEVER handles webhook secrets."""
        payment = await self._load_owned_payment(session, payment_reference, user_id)
        if payment.provider != "DEMO":
            raise AppError(
                "Local webhook simulation is only permitted for local_sandbox payments.",
                error_code="SIMULATION_NOT_ALLOWED",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        provider = self.registry.get("local_sandbox")
        payload_dict: dict[str, Any] = {
            "event_id": event_id or f"sbx_evt_{uuid.uuid4().hex[:12]}",
            "event_type": event_type,
            "payment_reference": payment_reference,
            "provider_payment_id": payment.provider_payment_id,
            "provider_refund_id": provider_refund_id,
            "amount_inr": str(
                quantize_inr(amount_inr if amount_inr is not None else payment.amount)
            ),
            "currency": payment.currency,
        }
        raw_body = json.dumps(payload_dict, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = provider.compute_webhook_signature(raw_body)
        return await self.process_provider_webhook(
            session,
            provider_id="local_sandbox",
            raw_body=raw_body,
            signature=sig,
        )
