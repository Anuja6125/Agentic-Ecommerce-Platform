from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError
from app.db.session import DbSession
from app.modules.hybrid_catalog_search.ingestion import (
    CatalogImportJobResponse,
    CatalogIngestionService,
)
from app.modules.hybrid_catalog_search.schemas import (
    CatalogStatusResponse,
    HybridSearchPlan,
    SearchPlanRequest,
)
from app.modules.hybrid_catalog_search.search_engine import (
    CatalogSearchResponse,
    CategorySummaryItem,
    HybridSearchEngine,
    ProductIntelligenceResponse,
    SortOption,
)

router = APIRouter(prefix="/catalog", tags=["5. Hybrid Catalog & Search Engine"])


class CsvImportJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: uuid.UUID | None = None
    merchant_code: str | None = Field(default=None, max_length=64)
    csv_content: str = Field(..., min_length=5)
    source_uri: str | None = Field(default=None, max_length=1024)


def _get_search_engine(request: Request) -> HybridSearchEngine:
    return request.app.state.hybrid_search_engine


def _get_ingestion_service(request: Request) -> CatalogIngestionService:
    return request.app.state.catalog_ingestion_service


@router.get("/status", response_model=CatalogStatusResponse, summary="Catalog search module status")
async def catalog_status(request: Request) -> CatalogStatusResponse:
    return request.app.state.container.hybrid_catalog_search.get_status()


@router.post(
    "/search/plan",
    response_model=HybridSearchPlan,
    summary="Build a typed hybrid (pgvector + lexical) search execution plan",
)
async def build_search_plan(payload: SearchPlanRequest, request: Request) -> HybridSearchPlan:
    return request.app.state.container.hybrid_catalog_search.build_search_plan(payload)


@router.get(
    "/search",
    response_model=CatalogSearchResponse,
    summary="Hybrid product search combining PostgreSQL FTS, pgvector, optional Typesense, and RRF",
)
async def search_catalog_api(
    request: Request,
    session: DbSession,
    q: Annotated[str | None, Query(max_length=300)] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
    brand: Annotated[str | None, Query(max_length=120)] = None,
    merchant_id: Annotated[uuid.UUID | None, Query()] = None,
    merchant: Annotated[str | None, Query(max_length=120)] = None,
    min_price: Annotated[Decimal | None, Query(ge=Decimal("0.00"))] = None,
    max_price: Annotated[Decimal | None, Query(ge=Decimal("0.00"))] = None,
    in_stock: Annotated[bool | None, Query()] = None,
    size: Annotated[str | None, Query(max_length=40)] = None,
    min_rating: Annotated[Decimal | None, Query(ge=Decimal("0.00"), le=Decimal("5.00"))] = None,
    sort_by: Annotated[SortOption, Query()] = "relevance",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CatalogSearchResponse:
    engine = _get_search_engine(request)
    return await engine.search(
        session,
        query=q,
        category=category,
        brand=brand,
        merchant_id=merchant_id,
        merchant=merchant,
        min_price=min_price,
        max_price=max_price,
        in_stock=in_stock,
        size=size,
        min_rating=min_rating,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/products/{product_id}",
    response_model=ProductIntelligenceResponse,
    summary="Retrieve full product intelligence, normalized specs, and multi-merchant offers",
)
async def get_catalog_product(
    product_id: uuid.UUID,
    request: Request,
    session: DbSession,
) -> ProductIntelligenceResponse:
    engine = _get_search_engine(request)
    return await engine.get_product_intelligence(session, product_id)


@router.get(
    "/categories",
    response_model=list[CategorySummaryItem],
    summary="List active product categories with live product counts",
)
async def list_catalog_categories(
    request: Request,
    session: DbSession,
) -> list[CategorySummaryItem]:
    engine = _get_search_engine(request)
    return await engine.list_categories(session)


@router.post(
    "/import",
    response_model=CatalogImportJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Import and normalize a merchant CSV catalog (multipart file or JSON payload)",
)
async def import_catalog_csv(
    request: Request,
    session: DbSession,
    file: UploadFile | None = None,
    merchant_id: Annotated[uuid.UUID | None, Form()] = None,
    merchant_code: Annotated[str | None, Form()] = None,
    source_uri: Annotated[str | None, Form()] = None,
) -> CatalogImportJobResponse:
    ingestion = _get_ingestion_service(request)
    content_type = (request.headers.get("content-type") or "").lower()

    if content_type.startswith("application/json"):
        raw_body = await request.json()
        parsed = CsvImportJsonRequest.model_validate(raw_body)
        return await ingestion.import_csv(
            session,
            csv_content=parsed.csv_content,
            merchant_id=parsed.merchant_id,
            merchant_code=parsed.merchant_code,
            source_uri=parsed.source_uri,
        )

    if file is None:
        raise AppError(
            "Provide either a multipart CSV 'file' or an application/json body with 'csv_content'.",
            error_code="CSV_FILE_REQUIRED",
        )

    raw_bytes = await file.read()
    try:
        csv_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError(
            "Uploaded CSV file must be UTF-8 encoded.",
            error_code="INVALID_CSV_ENCODING",
        ) from exc

    return await ingestion.import_csv(
        session,
        csv_content=csv_text,
        merchant_id=merchant_id,
        merchant_code=merchant_code,
        source_uri=source_uri or (f"upload://{file.filename}" if file.filename else None),
    )


@router.get(
    "/import/{job_id}",
    response_model=CatalogImportJobResponse,
    summary="Inspect catalog CSV ingestion job status, counts, and row-level validation errors",
)
async def get_catalog_import_job(
    job_id: uuid.UUID,
    request: Request,
    session: DbSession,
) -> CatalogImportJobResponse:
    ingestion = _get_ingestion_service(request)
    return await ingestion.get_import_job(session, job_id)
