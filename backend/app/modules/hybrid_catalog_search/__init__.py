"""Module 5: Hybrid Catalog & Search Engine."""

from app.modules.hybrid_catalog_search.interfaces import HybridCatalogSearchProtocol
from app.modules.hybrid_catalog_search.router import router
from app.modules.hybrid_catalog_search.service import (
    MODULE_DESCRIPTOR,
    HybridCatalogSearchService,
)

__all__ = [
    "HybridCatalogSearchProtocol",
    "HybridCatalogSearchService",
    "MODULE_DESCRIPTOR",
    "router",
]
