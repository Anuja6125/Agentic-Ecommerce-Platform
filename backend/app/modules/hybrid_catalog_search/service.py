from __future__ import annotations

from app.core.schemas import ModuleDescriptor
from app.modules.hybrid_catalog_search.schemas import (
    CatalogStatusResponse,
    HybridSearchPlan,
    SearchPlanRequest,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="hybrid_catalog_search",
    name="Hybrid Catalog & Search Engine",
    number=5,
    api_prefix="/api/v1/catalog",
    database_schema="catalog",
    stage="foundation",
    responsibility=(
        "Normalizes multi-merchant Indian product catalogs and prepares hybrid semantic "
        "(pgvector) + lexical (PostgreSQL FTS) retrieval and cross-merchant comparison."
    ),
    extraction_target="catalog-search-service",
)


class HybridCatalogSearchService:
    """Domain service managing hybrid search planning and pgvector index contracts."""

    EMBEDDING_DIMENSION = 1536
    DEFAULT_LEXICAL_WEIGHT = 0.4
    DEFAULT_VECTOR_WEIGHT = 0.6

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> CatalogStatusResponse:
        return CatalogStatusResponse(
            module=MODULE_DESCRIPTOR,
            embedding_dimension=self.EMBEDDING_DIMENSION,
        )

    def build_search_plan(self, payload: SearchPlanRequest) -> HybridSearchPlan:
        filters: dict[str, str | float] = {}
        if payload.max_price_inr is not None:
            filters["max_price_inr"] = float(payload.max_price_inr)
        if payload.category:
            filters["category"] = payload.category.strip().lower()

        return HybridSearchPlan(
            normalized_query=" ".join(payload.query.split()).lower(),
            lexical_weight=self.DEFAULT_LEXICAL_WEIGHT,
            vector_weight=self.DEFAULT_VECTOR_WEIGHT,
            filters=filters,
            limit=payload.limit,
        )
