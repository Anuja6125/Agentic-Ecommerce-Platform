from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.db.session import DbSession
from app.domains.catalog.repository import CatalogRepository
from app.domains.catalog.schemas import ProductCreateRequest, ProductResponse

router = APIRouter(prefix="/products", tags=["5. Hybrid Catalog & Search Engine"])


@router.post(
    "",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a catalog product with variants, merchant prices, inventory, and specs",
)
async def create_product(
    payload: ProductCreateRequest,
    session: DbSession,
) -> ProductResponse:
    repo = CatalogRepository(session)
    product = await repo.create_product(payload)
    return ProductResponse.model_validate(product)


@router.get(
    "",
    response_model=list[ProductResponse],
    summary="List catalog products with multi-merchant pricing, inventory, and filtering",
)
async def list_products(
    session: DbSession,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    merchant_id: Annotated[uuid.UUID | None, Query()] = None,
    brand: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    min_price: Annotated[Decimal | None, Query(ge=Decimal("0.00"))] = None,
    max_price: Annotated[Decimal | None, Query(ge=Decimal("0.00"))] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ProductResponse]:
    repo = CatalogRepository(session)
    products = await repo.list_products(
        category_id=category_id,
        merchant_id=merchant_id,
        brand=brand,
        search=search,
        min_price=min_price,
        max_price=max_price,
        limit=limit,
        offset=offset,
    )
    return [ProductResponse.model_validate(p) for p in products]


@router.get(
    "/{product_id}",
    response_model=ProductResponse,
    summary="Retrieve a product with variants, merchant prices, inventory, specs, and reviews",
)
async def get_product(
    product_id: uuid.UUID,
    session: DbSession,
) -> ProductResponse:
    repo = CatalogRepository(session)
    product = await repo.get_product_by_id(product_id)
    return ProductResponse.model_validate(product)
