from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor


class SearchPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=2, max_length=500)
    max_price_inr: Decimal | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=10, ge=1, le=50)


class HybridSearchPlan(BaseModel):
    normalized_query: str
    lexical_weight: float
    vector_weight: float
    filters: dict[str, str | float]
    limit: int
    index_status: Literal["pgvector_prepared_catalog_empty"] = "pgvector_prepared_catalog_empty"


class CatalogStatusResponse(BaseModel):
    module: ModuleDescriptor
    search_strategy: Literal["hybrid_pgvector_fts_rrf"] = "hybrid_pgvector_fts_rrf"
    embedding_dimension: int
    currency: Literal["INR"] = "INR"
