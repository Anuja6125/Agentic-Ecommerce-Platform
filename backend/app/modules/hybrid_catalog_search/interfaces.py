from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.hybrid_catalog_search.schemas import (
    CatalogStatusResponse,
    HybridSearchPlan,
    SearchPlanRequest,
)


class HybridCatalogSearchProtocol(Protocol):
    """Typed boundary contract for Hybrid Catalog & Search Engine."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> CatalogStatusResponse: ...

    def build_search_plan(self, payload: SearchPlanRequest) -> HybridSearchPlan: ...
