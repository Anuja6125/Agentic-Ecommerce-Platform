from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.core.errors import AppError
from app.db.session import DbSession
from app.domains.checkout.schemas import (
    SandboxPaymentSummary,
    SandboxWebhookRequest,
    SandboxWebhookResponse,
)
from app.modules.payment_settlement.schemas import (
    PaymentSettlementStatusResponse,
    UpiVpaValidationRequest,
    UpiVpaValidationResponse,
)
from app.modules.payment_settlement.upi_engine import UpiPaymentSettlementEngine
from app.modules.payment_settlement.upi_schemas import (
    AutoPayCapabilitiesResponse,
    AutoPayMandateCreateRequest,
    PaymentProviderId,
    PaymentProvidersListResponse,
    PaymentReceiptResponse,
    ProviderWebhookResponse,
    SettlementBatchRead,
    SettlementExceptionRead,
    SettlementImportRequest,
    UpiCollectCreateRequest,
    UpiIntentCreateRequest,
    UpiPaymentInitiationResponse,
    UpiRefundCreateRequest,
    UpiRefundRead,
    UpiReturnRequest,
    UpiReturnResponse,
)

router = APIRouter(prefix="/payments", tags=["8. Payment & Settlement Engine"])


def _get_upi_engine(request: Request) -> UpiPaymentSettlementEngine:
    engine = getattr(request.app.state, "upi_payment_engine", None)
    if engine is None:
        raise AppError(
            "Native UPI payment engine is not initialized.",
            error_code="SERVICE_UNAVAILABLE",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return engine


@router.get(
    "/status",
    response_model=PaymentSettlementStatusResponse,
    summary="Payments module status",
)
async def payments_status(request: Request) -> PaymentSettlementStatusResponse:
    return request.app.state.container.payment_settlement.get_status()


@router.get(
    "/providers",
    response_model=PaymentProvidersListResponse,
    summary="Discover payment providers, health status, and UPI/AutoPay/RuPay capabilities",
)
async def list_payment_providers(request: Request) -> PaymentProvidersListResponse:
    engine = _get_upi_engine(request)
    return await engine.list_providers()


@router.post(
    "/upi/validate-vpa",
    response_model=UpiVpaValidationResponse,
    summary="Validate UPI VPA syntax and idempotency key (no live PSP call)",
)
async def validate_upi_vpa(
    payload: UpiVpaValidationRequest, request: Request
) -> UpiVpaValidationResponse:
    return request.app.state.container.payment_settlement.validate_upi_vpa(payload)


@router.post(
    "/upi/intent",
    response_model=UpiPaymentInitiationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate UPI Intent payment (requires explicit USER confirmation)",
)
async def initiate_upi_intent(
    payload: UpiIntentCreateRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UpiPaymentInitiationResponse:
    assert_actor_owns_user(auth, payload.user_id)
    engine = _get_upi_engine(request)
    try:
        res = await engine.initiate_upi_intent(session, payload)
        await session.commit()
        return res
    except AppError:
        await session.commit()
        raise
    except Exception:
        await session.rollback()
        raise


@router.post(
    "/upi/collect",
    response_model=UpiPaymentInitiationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate UPI Collect request with VPA validation and expiry (no UPI PIN ever stored)",
)
async def initiate_upi_collect(
    payload: UpiCollectCreateRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UpiPaymentInitiationResponse:
    assert_actor_owns_user(auth, payload.user_id)
    engine = _get_upi_engine(request)
    try:
        res = await engine.initiate_upi_collect(session, payload)
        await session.commit()
        return res
    except AppError:
        await session.commit()
        raise
    except Exception:
        await session.rollback()
        raise


@router.post(
    "/upi/{payment_reference}/return",
    response_model=UpiReturnResponse,
    summary="Verify server-side payment status after client UPI deep-link return",
)
async def verify_upi_return(
    payment_reference: str,
    payload: UpiReturnRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UpiReturnResponse:
    assert_actor_owns_user(auth, payload.user_id)
    engine = _get_upi_engine(request)
    res = await engine.handle_upi_return(session, payment_reference=payment_reference, req=payload)
    await session.commit()
    return res


@router.post(
    "/upi/{payment_reference}/simulate-webhook",
    response_model=ProviderWebhookResponse,
    summary="Trigger server-signed local_sandbox webhook (keeps secrets off frontend)",
)
async def simulate_upi_sandbox_webhook(
    payment_reference: str,
    user_id: Annotated[uuid.UUID, Query()],
    event_type: Annotated[str, Query()],
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
    event_id: Annotated[str | None, Query()] = None,
    provider_refund_id: Annotated[str | None, Query()] = None,
) -> ProviderWebhookResponse:
    assert_actor_owns_user(auth, user_id)
    engine = _get_upi_engine(request)
    res = await engine.simulate_local_sandbox_webhook(
        session,
        payment_reference=payment_reference,
        user_id=user_id,
        event_type=event_type,
        event_id=event_id,
        provider_refund_id=provider_refund_id,
    )
    await session.commit()
    return res


@router.get(
    "/upi/{payment_reference}",
    response_model=PaymentReceiptResponse,
    summary="Retrieve owned UPI payment receipt, immutable ledger events, and refund status",
)
async def get_upi_payment_receipt(
    payment_reference: str,
    user_id: Annotated[uuid.UUID, Query()],
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> PaymentReceiptResponse:
    assert_actor_owns_user(auth, user_id)
    engine = _get_upi_engine(request)
    res = await engine.get_payment_receipt(
        session, payment_reference=payment_reference, user_id=user_id
    )
    await session.commit()
    return res


@router.post(
    "/webhooks/{provider}",
    response_model=ProviderWebhookResponse,
    summary="Ingest authenticated HMAC-SHA256 provider payment/refund webhook",
)
async def process_provider_webhook(
    provider: PaymentProviderId,
    request: Request,
    session: DbSession,
    x_webhook_signature: Annotated[str | None, Header(alias="X-Webhook-Signature")] = None,
    x_razorpay_signature: Annotated[str | None, Header(alias="X-Razorpay-Signature")] = None,
) -> ProviderWebhookResponse:
    engine = _get_upi_engine(request)
    raw_body = await request.body()
    sig = x_webhook_signature or x_razorpay_signature
    try:
        res = await engine.process_provider_webhook(
            session, provider_id=provider, raw_body=raw_body, signature=sig
        )
        await session.commit()
        return res
    except AppError:
        await session.commit()
        raise
    except Exception:
        await session.rollback()
        raise


@router.post(
    "/upi/{payment_reference}/refunds",
    response_model=UpiRefundRead,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate provider-backed full or partial UPI refund (finalized only via webhook)",
)
async def initiate_upi_refund(
    payment_reference: str,
    payload: UpiRefundCreateRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> UpiRefundRead:
    assert_actor_owns_user(auth, payload.user_id)
    engine = _get_upi_engine(request)
    res = await engine.initiate_upi_refund(
        session, payment_reference=payment_reference, req=payload
    )
    await session.commit()
    return res


@router.post(
    "/settlements/import",
    response_model=SettlementBatchRead,
    status_code=status.HTTP_201_CREATED,
    summary="Import and reconcile a daily provider settlement report",
)
async def import_settlement_report(
    payload: SettlementImportRequest,
    request: Request,
    session: DbSession,
) -> SettlementBatchRead:
    engine = _get_upi_engine(request)
    res = await engine.import_settlement_report(session, payload)
    await session.commit()
    return res


@router.get(
    "/settlements/batches",
    response_model=list[SettlementBatchRead],
    summary="List daily settlement reconciliation batches for Finance visibility",
)
async def list_settlement_batches(
    request: Request,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[SettlementBatchRead]:
    engine = _get_upi_engine(request)
    return await engine.list_settlement_batches(session, limit=limit)


@router.get(
    "/settlements/exceptions",
    response_model=list[SettlementExceptionRead],
    summary="List unmatched, short-paid, overpaid, and duplicate settlement exceptions",
)
async def list_settlement_exceptions(
    request: Request,
    session: DbSession,
    batch_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[SettlementExceptionRead]:
    engine = _get_upi_engine(request)
    return await engine.list_settlement_exceptions(session, batch_id=batch_id, limit=limit)


@router.get(
    "/autopay/capabilities",
    response_model=AutoPayCapabilitiesResponse,
    summary="Inspect UPI AutoPay mandate capability and disabled-state safety boundary",
)
async def get_autopay_capabilities(request: Request) -> AutoPayCapabilitiesResponse:
    engine = _get_upi_engine(request)
    return engine.get_autopay_capabilities()


@router.post(
    "/autopay/mandates",
    summary="UPI AutoPay mandate boundary (blocked while AutoPay is disabled)",
)
async def create_autopay_mandate(
    payload: AutoPayMandateCreateRequest,
    request: Request,
    session: DbSession,
) -> dict[str, str]:
    engine = _get_upi_engine(request)
    try:
        await engine.create_autopay_mandate(session, payload)
        await session.commit()
        return {"status": "blocked"}
    except AppError:
        await session.commit()
        raise


@router.post(
    "/sandbox/webhooks",
    response_model=SandboxWebhookResponse,
    summary="Process an idempotent local sandbox payment webhook (simulated only)",
)
async def process_sandbox_webhook(
    payload: SandboxWebhookRequest,
    request: Request,
    session: DbSession,
) -> SandboxWebhookResponse:
    return await request.app.state.checkout_service.process_sandbox_webhook(session, payload)


@router.get(
    "/sandbox/status/{payment_reference}",
    response_model=SandboxPaymentSummary,
    summary="Inspect local sandbox payment status and linked order ID",
)
async def get_sandbox_payment_status(
    payment_reference: str,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> SandboxPaymentSummary:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    return await request.app.state.checkout_service.get_payment_status(
        session, payment_reference, user_id=effective_uid
    )
