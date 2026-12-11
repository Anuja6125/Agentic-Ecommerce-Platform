from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TypesenseSearchHit:
    product_id: str
    score: float
    rank: int


@dataclass(frozen=True)
class TypesenseSearchResponse:
    available: bool
    status: str
    hits: list[TypesenseSearchHit]
    error: str | None = None


class TypesenseSearchAdapter:
    """Optional Typesense keyword & faceted search adapter with honest graceful fallback."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def is_configured(self) -> bool:
        return self._settings.has_typesense_configured

    def _headers(self) -> dict[str, str]:
        return {"X-TYPESENSE-API-KEY": self._settings.typesense_api_key}

    async def check_health(self) -> dict[str, Any]:
        if not self.is_configured:
            return {
                "configured": False,
                "available": False,
                "status": "not_configured",
                "collection": self._settings.typesense_collection,
            }

        url = f"{self._settings.typesense_url.rstrip('/')}/health"
        try:
            async with httpx.AsyncClient(timeout=self._settings.typesense_timeout_seconds) as c:
                resp = await c.get(url, headers=self._headers())
            ok = resp.status_code == 200 and resp.json().get("ok") is True
            return {
                "configured": True,
                "available": ok,
                "status": "healthy" if ok else "unhealthy",
                "collection": self._settings.typesense_collection,
            }
        except Exception as exc:
            logger.warning("Typesense health check failed: %s", exc)
            return {
                "configured": True,
                "available": False,
                "status": "unavailable_fallback",
                "collection": self._settings.typesense_collection,
                "error": str(exc),
            }

    async def search(
        self,
        *,
        query: str,
        category: str | None = None,
        brand: str | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        limit: int = 20,
    ) -> TypesenseSearchResponse:
        if not self.is_configured:
            return TypesenseSearchResponse(
                available=False,
                status="not_configured",
                hits=[],
            )

        filter_parts: list[str] = []
        if category:
            filter_parts.append(f"category_slug:={category}")
        if brand:
            filter_parts.append(f"brand:={brand}")
        if min_price is not None:
            filter_parts.append(f"min_price:>={min_price}")
        if max_price is not None:
            filter_parts.append(f"min_price:<={max_price}")

        params: dict[str, Any] = {
            "q": query or "*",
            "query_by": "name,brand,category_name,description,attributes_text",
            "per_page": limit,
        }
        if filter_parts:
            params["filter_by"] = " && ".join(filter_parts)

        url = (
            f"{self._settings.typesense_url.rstrip('/')}/collections/"
            f"{self._settings.typesense_collection}/documents/search"
        )
        try:
            async with httpx.AsyncClient(timeout=self._settings.typesense_timeout_seconds) as c:
                resp = await c.get(url, headers=self._headers(), params=params)
                resp.raise_for_status()
                payload = resp.json()

            hits: list[TypesenseSearchHit] = []
            for rank, raw_hit in enumerate(payload.get("hits", []), start=1):
                doc = raw_hit.get("document", {})
                pid = str(doc.get("id", ""))
                if not pid:
                    continue
                hits.append(
                    TypesenseSearchHit(
                        product_id=pid,
                        score=float(raw_hit.get("text_match", 0.0)),
                        rank=rank,
                    )
                )
            return TypesenseSearchResponse(available=True, status="live", hits=hits)
        except Exception as exc:
            err_detail = str(exc) or type(exc).__name__
            logger.warning(
                "Typesense search failed; falling back to PostgreSQL FTS: %s",
                err_detail,
            )
            return TypesenseSearchResponse(
                available=False,
                status="unavailable_fallback",
                hits=[],
                error=err_detail,
            )
