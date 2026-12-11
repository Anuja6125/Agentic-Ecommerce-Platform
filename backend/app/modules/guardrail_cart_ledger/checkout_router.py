from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.db.session import DbSession
from app.domains.checkout.schemas import (
    CheckoutCancelRequest,
    CheckoutConfirmRequest,
    CheckoutCreateRequest,
    CheckoutSessionResponse,
    CheckoutValidateRequest,
    CheckoutValidationResponse,
)
from app.modules.guardrail_cart_ledger.checkout_service import CheckoutExecutionService

router = APIRouter(prefix="/checkout", tags=["7. Deterministic Guardrail & Cart Ledger"])


def _get_checkout_service(request: Request) -> CheckoutExecutionService:
    return request.app.state.checkout_service


@router.post(
    "/validate",
    response_model=CheckoutValidationResponse,
    summary="Revalidate cart against live PostgreSQL prices, stock, GST, delivery, and coupons",
)
async def validate_checkout(
    payload: CheckoutValidateRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CheckoutValidationResponse:
    assert_actor_owns_user(auth, payload.user_id)
    service = _get_checkout_service(request)
    return await service.validate_checkout(session, payload)


@router.post(
    "/sessions",
    response_model=CheckoutSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an immutable checkout snapshot with inventory holds (idempotent)",
)
async def create_checkout_session(
    payload: CheckoutCreateRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CheckoutSessionResponse:
    assert_actor_owns_user(auth, payload.user_id)
    service = _get_checkout_service(request)
    return await service.create_checkout_session(session, payload)


@router.get(
    "/sessions/{checkout_id}",
    response_model=CheckoutSessionResponse,
    summary="Retrieve a checkout session snapshot, reservations, audit events, and payment status",
)
async def get_checkout_session(
    checkout_id: uuid.UUID,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> CheckoutSessionResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    service = _get_checkout_service(request)
    return await service.get_checkout_session(session, checkout_id, user_id=effective_uid)


@router.post(
    "/sessions/{checkout_id}/confirm",
    response_model=CheckoutSessionResponse,
    summary="Explicitly confirm checkout (USER-only guardrail) and initiate local sandbox payment",
)
async def confirm_checkout_session(
    checkout_id: uuid.UUID,
    payload: CheckoutConfirmRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CheckoutSessionResponse:
    assert_actor_owns_user(auth, payload.user_id)
    service = _get_checkout_service(request)
    return await service.confirm_checkout(session, checkout_id, payload)


@router.post(
    "/sessions/{checkout_id}/cancel",
    response_model=CheckoutSessionResponse,
    summary="Cancel a checkout session and release reserved inventory safely",
)
async def cancel_checkout_session(
    checkout_id: uuid.UUID,
    payload: CheckoutCancelRequest,
    request: Request,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CheckoutSessionResponse:
    assert_actor_owns_user(auth, payload.user_id)
    service = _get_checkout_service(request)
    return await service.cancel_checkout(session, checkout_id, payload)
