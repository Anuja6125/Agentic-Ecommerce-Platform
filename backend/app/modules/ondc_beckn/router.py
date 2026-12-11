from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.core.errors import AppError
from app.db.session import get_db_session
from app.modules.ondc_beckn.beckn_schemas import (
    BecknAckResponse,
    BecknCallbackAction,
    OndcCancelRequest,
    OndcCancelResponse,
    OndcConfirmRequest,
    OndcConfirmResponse,
    OndcDeadLetterRead,
    OndcInitRequest,
    OndcInitResponse,
    OndcNetworkHealthResponse,
    OndcSearchRequest,
    OndcSearchResponse,
    OndcSelectRequest,
    OndcSelectResponse,
    OndcStatusRequest,
    OndcStatusResponse,
    OndcTransactionDetailResponse,
    OndcTransactionSummaryRead,
    OndcUpdateRequest,
    OndcUpdateResponse,
)
from app.modules.ondc_beckn.service import (
    OndcBuyerAppService,
    OndcNotFoundError,
    OndcOwnershipError,
    OndcStateError,
)


def _get_ondc_service(request: Request) -> OndcBuyerAppService:
    svc = getattr(request.app.state, "ondc_service", None)
    if svc is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ONDC Beckn Buyer App service is not initialized.",
        )
    return svc


DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
OndcServiceDep = Annotated[OndcBuyerAppService, Depends(_get_ondc_service)]


def _raise_ondc_http_error(exc: Exception) -> None:
    if isinstance(exc, AppError):
        raise exc
    if isinstance(exc, OndcOwnershipError):
        raise AppError(
            str(exc),
            error_code="ONDC_TRANSACTION_OWNERSHIP_DENIED",
            status_code=status.HTTP_403_FORBIDDEN,
        ) from exc
    if isinstance(exc, OndcNotFoundError):
        raise AppError(
            str(exc),
            error_code="ONDC_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        ) from exc
    if isinstance(exc, OndcStateError):
        raise AppError(
            str(exc),
            error_code="ONDC_STATE_ERROR",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    raise exc


def build_ondc_router() -> APIRouter:
    router = APIRouter(
        prefix="/api/v1/ondc",
        tags=["6. Commerce Execution & MCP Hub"],
    )

    @router.get(
        "/health",
        response_model=OndcNetworkHealthResponse,
        summary="ONDC Beckn Buyer App network health and simulator status",
    )
    async def ondc_health(
        session: DbSessionDep,
        service: OndcServiceDep,
    ) -> OndcNetworkHealthResponse:
        return await service.get_network_health(session)

    @router.get(
        "/transactions",
        response_model=list[OndcTransactionSummaryRead],
        summary="List ONDC Beckn Buyer App transactions",
    )
    async def list_ondc_transactions(
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
        user_id: Annotated[uuid.UUID | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> list[OndcTransactionSummaryRead]:
        effective_uid = resolve_scoped_user_id(auth, user_id)
        return await service.list_transactions(session, user_id=effective_uid, limit=limit)

    @router.get(
        "/transactions/{transaction_id}",
        response_model=OndcTransactionDetailResponse,
        summary="Inspect an ONDC Beckn transaction, signed messages, and dead letters",
    )
    async def get_ondc_transaction(
        transaction_id: str,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
        user_id: Annotated[uuid.UUID | None, Query()] = None,
    ) -> OndcTransactionDetailResponse:
        effective_uid = resolve_scoped_user_id(auth, user_id)
        try:
            return await service.get_transaction_detail(
                session, transaction_id=transaction_id, user_id=effective_uid
            )
        except Exception as exc:
            _raise_ondc_http_error(exc)
            raise

    @router.get(
        "/dead-letters",
        response_model=list[OndcDeadLetterRead],
        summary="List ONDC dead-letter records (invalid sigs, timeouts, out-of-order callbacks)",
    )
    async def list_ondc_dead_letters(
        session: DbSessionDep,
        service: OndcServiceDep,
        transaction_id: Annotated[str | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[OndcDeadLetterRead]:
        return await service.list_dead_letters(
            session, transaction_id=transaction_id, limit=limit
        )

    @router.post(
        "/search",
        response_model=OndcSearchResponse,
        status_code=status.HTTP_201_CREATED,
        summary="Execute Beckn search across ONDC sellers and normalize offers",
    )
    async def ondc_search(
        payload: OndcSearchRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcSearchResponse:
        if getattr(payload, "user_id", None) is not None:
            assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.search(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/select",
        response_model=OndcSelectResponse,
        summary="Execute Beckn select with live price, stock, GST, and shipping revalidation",
    )
    async def ondc_select(
        payload: OndcSelectRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcSelectResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.select(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/init",
        response_model=OndcInitResponse,
        summary="Execute Beckn init to lock billing/fulfillment terms before user confirmation",
    )
    async def ondc_init(
        payload: OndcInitRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcInitResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.init(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/confirm",
        response_model=OndcConfirmResponse,
        summary="Execute Beckn confirm (requires explicit USER confirmation & idempotency key)",
    )
    async def ondc_confirm(
        payload: OndcConfirmRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcConfirmResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.confirm(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.commit() if isinstance(exc, AppError) else await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/status",
        response_model=OndcStatusResponse,
        summary="Execute Beckn status and synchronize parent/seller fulfillment state",
    )
    async def ondc_status(
        payload: OndcStatusRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcStatusResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.status(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/cancel",
        response_model=OndcCancelResponse,
        summary="Execute Beckn cancel for one seller fulfillment group or full ONDC order",
    )
    async def ondc_cancel(
        payload: OndcCancelRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcCancelResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.cancel(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/update",
        response_model=OndcUpdateResponse,
        summary="Execute Beckn update for delivery or order instructions",
    )
    async def ondc_update(
        payload: OndcUpdateRequest,
        session: DbSessionDep,
        service: OndcServiceDep,
        auth: OptionalShopperAuth,
    ) -> OndcUpdateResponse:
        assert_actor_owns_user(auth, payload.user_id)
        try:
            result = await service.update(session, payload)
            await session.commit()
            return result
        except Exception as exc:
            await session.rollback()
            _raise_ondc_http_error(exc)
            raise

    @router.post(
        "/callbacks/{action}",
        response_model=BecknAckResponse,
        summary="Ingest signed asynchronous ONDC Beckn callback (on_search..on_update)",
    )
    async def ondc_callback(
        action: BecknCallbackAction,
        request: Request,
        session: DbSessionDep,
        service: OndcServiceDep,
        authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    ) -> BecknAckResponse:
        raw_body = await request.body()
        ack = await service.handle_callback(
            session,
            action=action,
            raw_body=raw_body,
            authorization_header=authorization,
        )
        await session.commit()
        return ack

    return router
