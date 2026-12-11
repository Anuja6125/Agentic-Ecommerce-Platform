from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.db.session import DbSession
from app.domains.merchants.repository import MerchantRepository
from app.domains.merchants.schemas import (
    MerchantCreateRequest,
    MerchantIntegrationType,
    MerchantResponse,
    MerchantStatus,
)

router = APIRouter(prefix="/merchants", tags=["5. Hybrid Catalog & Search Engine"])


@router.post(
    "",
    response_model=MerchantResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new merchant with integration connector and operational settings",
)
async def create_merchant(
    payload: MerchantCreateRequest,
    session: DbSession,
) -> MerchantResponse:
    repo = MerchantRepository(session)
    merchant = await repo.create_merchant(payload)
    return MerchantResponse.model_validate(merchant)


@router.get(
    "",
    response_model=list[MerchantResponse],
    summary="List active merchants with optional filtering by integration type and status",
)
async def list_merchants(
    session: DbSession,
    integration_type: Annotated[MerchantIntegrationType | None, Query()] = None,
    merchant_status: Annotated[MerchantStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[MerchantResponse]:
    repo = MerchantRepository(session)
    merchants = await repo.list_merchants(
        integration_type=integration_type,
        status=merchant_status,
        limit=limit,
        offset=offset,
    )
    return [MerchantResponse.model_validate(m) for m in merchants]
