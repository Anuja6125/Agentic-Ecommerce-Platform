from __future__ import annotations

import re
import time
import uuid
from collections import Counter
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFoundError
from app.domains.catalog.models import (
    Product,
    ProductCategory,
    ProductVariant,
)
from app.domains.merchants.models import Merchant
from app.modules.hybrid_catalog_search.embeddings import (
    EmbeddingProvider,
    build_product_canonical_text,
    compute_text_hash,
    normalize_product_comparison_fields,
)
from app.modules.hybrid_catalog_search.typesense_client import TypesenseSearchAdapter

SortOption = Literal["relevance", "price_asc", "price_desc", "rating", "popularity"]

RRF_K = 60
LEXICAL_WEIGHT = 0.45
SEMANTIC_WEIGHT = 0.55
TYPESENSE_WEIGHT = 0.25

STOP_WORDS = {
    "i",
    "me",
    "my",
    "need",
    "want",
    "find",
    "show",
    "search",
    "looking",
    "for",
    "a",
    "an",
    "the",
    "please",
    "under",
    "below",
    "less",
    "than",
    "above",
    "over",
    "between",
    "inr",
    "rs",
    "rupees",
    "size",
    "in",
    "of",
    "with",
    "best",
    "good",
    "top",
    "buy",
    "get",
    "some",
}

CATEGORY_SYNONYMS: dict[str, str] = {
    "shoe": "footwear",
    "shoes": "footwear",
    "sneaker": "footwear",
    "sneakers": "footwear",
    "boots": "footwear",
    "footwear": "footwear",
    "running": "footwear",
    "walking": "footwear",
    "kurta": "apparel",
    "shirt": "apparel",
    "jeans": "apparel",
    "tshirt": "apparel",
    "t-shirt": "apparel",
    "clothes": "apparel",
    "apparel": "apparel",
    "fashion": "apparel",
    "headphone": "electronics",
    "headphones": "electronics",
    "earbud": "electronics",
    "earbuds": "electronics",
    "smartwatch": "electronics",
    "watch": "electronics",
    "charger": "electronics",
    "mouse": "electronics",
    "neckband": "electronics",
    "electronics": "electronics",
    "cooker": "home-kitchen",
    "flask": "home-kitchen",
    "fryer": "home-kitchen",
    "tawa": "home-kitchen",
    "fan": "home-kitchen",
    "kitchen": "home-kitchen",
    "lunch": "home-kitchen",
    "serum": "personal-care",
    "sunscreen": "personal-care",
    "cleanser": "personal-care",
    "trimmer": "personal-care",
    "cream": "personal-care",
    "skincare": "personal-care",
    "toner": "personal-care",
}


class RelevanceSignals(BaseModel):
    lexical_score: float = 0.0
    lexical_rank: int | None = None
    semantic_score: float = 0.0
    semantic_rank: int | None = None
    typesense_rank: int | None = None
    rrf_score: float = 0.0
    preference_boost: float = 0.0
    final_score: float = 0.0
    matched_fields: list[str] = Field(default_factory=list)
    explanation: str = ""


class CatalogSearchItem(BaseModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str
    merchant_integration_type: str
    merchant_offer_count: int = 1
    slug: str
    name: str
    brand: str
    category: str
    category_slug: str
    sku: str
    variant_name: str
    size: str | None = None
    color: str | None = None
    available_sizes: list[str] = Field(default_factory=list)
    currency: str = "INR"
    mrp: Decimal
    selling_price: Decimal
    discount_pct: Decimal
    gst_rate_pct: Decimal
    available_quantity: int
    in_stock: bool
    average_rating: Decimal
    review_count: int
    image_url: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    normalized_attributes: dict[str, str] = Field(default_factory=dict)
    relevance_signals: RelevanceSignals


class CatalogSearchFacets(BaseModel):
    categories: list[dict[str, Any]] = Field(default_factory=list)
    brands: list[dict[str, Any]] = Field(default_factory=list)
    merchants: list[dict[str, Any]] = Field(default_factory=list)
    sizes: list[str] = Field(default_factory=list)
    min_price_inr: Decimal | None = None
    max_price_inr: Decimal | None = None


class CatalogSearchMetadata(BaseModel):
    query: str | None = None
    ranking_strategy: str = "weighted_rrf_pg_fts_pgvector"
    lexical_engine: str = "postgresql_fts_gin"
    semantic_mode: Literal[
        "live_pgvector",
        "deterministic_fallback_pgvector",
        "unavailable_no_embeddings",
        "not_applied_browse_mode",
    ]
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_cached: bool = False
    typesense_status: str = "not_configured"
    fallback_notice: str | None = None
    applied_filters: dict[str, Any] = Field(default_factory=dict)
    sort_by: SortOption = "relevance"
    latency_ms: int = 0


class CatalogSearchResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[CatalogSearchItem]
    facets: CatalogSearchFacets
    search_metadata: CatalogSearchMetadata


class ProductMerchantOfferDetail(BaseModel):
    variant_id: uuid.UUID
    sku: str
    variant_name: str
    size: str | None
    color: str | None
    merchant_id: uuid.UUID
    merchant_code: str
    merchant_name: str
    integration_type: str
    currency: str
    mrp: Decimal
    selling_price: Decimal
    discount_pct: Decimal
    stock_quantity: int
    available_quantity: int
    in_stock: bool
    warehouse_code: str | None = None


class ProductIntelligenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: uuid.UUID
    slug: str
    name: str
    brand: str
    category_id: uuid.UUID
    category_name: str
    category_slug: str
    short_description: str | None
    description: str
    hsn_code: str | None
    gst_rate_pct: Decimal
    average_rating: Decimal
    review_count: int
    best_price_inr: Decimal | None
    mrp_inr: Decimal | None
    has_embedding: bool
    embedding_provider: str | None
    images: list[dict[str, Any]]
    raw_attributes: dict[str, str]
    normalized_comparison_fields: dict[str, str]
    offers: list[ProductMerchantOfferDetail]
    reviews: list[dict[str, Any]]


class CategorySummaryItem(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    description: str | None
    display_order: int
    product_count: int


def _normalize_size_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]", "", raw.lower().replace("uk", "").replace("size", ""))


def _size_matches(variant_size: str | None, requested_size: str | None) -> bool:
    if not requested_size:
        return True
    if not variant_size:
        return False
    v_low = variant_size.lower().strip()
    r_low = requested_size.lower().strip()
    if r_low == v_low or r_low in v_low or v_low in r_low:
        return True
    return _normalize_size_token(v_low) == _normalize_size_token(r_low)


def _format_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


async def ensure_product_embedding(
    product: Product,
    *,
    category_name: str | None,
    attributes: dict[str, str],
    embedding_provider: EmbeddingProvider,
) -> bool:
    """Generate and cache product embedding only when canonical text hash changed."""
    canonical_text = build_product_canonical_text(
        name=product.name,
        brand=product.brand,
        category=category_name,
        short_description=product.short_description,
        description=product.description,
        attributes=attributes,
    )
    text_hash = compute_text_hash(canonical_text)
    if product.embedding is not None and product.embedding_hash == text_hash:
        return False

    result = await embedding_provider.embed_text(canonical_text)
    product.embedding = result.vector
    product.embedding_hash = text_hash
    meta = dict(product.metadata_json or {})
    meta["embedding_mode"] = result.mode
    meta["embedding_provider"] = result.provider
    meta["embedding_model"] = result.model
    product.metadata_json = meta
    return True


class HybridSearchEngine:
    """Combines PostgreSQL FTS, pgvector semantic search, optional Typesense, and RRF."""

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        typesense_adapter: TypesenseSearchAdapter,
    ) -> None:
        self._embeddings = embedding_provider
        self._typesense = typesense_adapter

    @property
    def embedding_provider(self) -> EmbeddingProvider:
        return self._embeddings

    @property
    def typesense_adapter(self) -> TypesenseSearchAdapter:
        return self._typesense

    async def _run_pg_fts(self, session: AsyncSession, query_text: str) -> dict[uuid.UUID, float]:
        sql = text(
            """
            SELECT id,
                   ts_rank_cd(
                       to_tsvector(
                           'english',
                           coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' ||
                           coalesce(short_description, '') || ' ' || coalesce(description, '')
                       ),
                       websearch_to_tsquery('english', :q)
                   ) AS rank_score
            FROM products
            WHERE deleted_at IS NULL
              AND is_active = true
              AND to_tsvector(
                  'english',
                  coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' ||
                  coalesce(short_description, '') || ' ' || coalesce(description, '')
              ) @@ websearch_to_tsquery('english', :q)
            ORDER BY rank_score DESC
            LIMIT 100
            """
        )
        try:
            rows = (await session.execute(sql, {"q": query_text})).fetchall()
            return {row[0]: float(row[1]) for row in rows if float(row[1]) > 0}
        except Exception:
            # Fallback to plainto_tsquery for queries with unusual punctuation
            plain_sql = text(
                """
                SELECT id,
                       ts_rank_cd(
                           to_tsvector(
                               'english',
                               coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' ||
                               coalesce(short_description, '') || ' ' || coalesce(description, '')
                           ),
                           plainto_tsquery('english', :q)
                       ) AS rank_score
                FROM products
                WHERE deleted_at IS NULL
                  AND is_active = true
                  AND to_tsvector(
                      'english',
                      coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' ||
                      coalesce(short_description, '') || ' ' || coalesce(description, '')
                  ) @@ plainto_tsquery('english', :q)
                ORDER BY rank_score DESC
                LIMIT 100
                """
            )
            rows = (await session.execute(plain_sql, {"q": query_text})).fetchall()
            return {row[0]: float(row[1]) for row in rows if float(row[1]) > 0}

    async def _run_pgvector_search(
        self,
        session: AsyncSession,
        query_vector: list[float],
    ) -> dict[uuid.UUID, float]:
        vec_literal = _format_pgvector(query_vector)
        sql = text(
            """
            SELECT id,
                   1.0 - (embedding <=> CAST(:vec AS vector)) AS cosine_sim
            FROM products
            WHERE deleted_at IS NULL
              AND is_active = true
              AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:vec AS vector) ASC
            LIMIT 100
            """
        )
        rows = (await session.execute(sql, {"vec": vec_literal})).fetchall()
        return {row[0]: max(float(row[1]), 0.0) for row in rows}

    async def search(
        self,
        session: AsyncSession,
        *,
        query: str | None = None,
        category: str | None = None,
        brand: str | None = None,
        merchant_id: uuid.UUID | None = None,
        merchant: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        in_stock: bool | None = None,
        size: str | None = None,
        min_rating: Decimal | None = None,
        preferred_brands: list[str] | None = None,
        sort_by: SortOption = "relevance",
        limit: int = 20,
        offset: int = 0,
    ) -> CatalogSearchResponse:
        started = time.perf_counter()
        cleaned_query = " ".join((query or "").split()) or None

        # 1. Load active products with variants, prices, inventory, category, images, attributes
        prod_stmt = (
            select(Product)
            .where(Product.deleted_at.is_(None), Product.is_active.is_(True))
            .options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.attributes),
                selectinload(Product.variants).selectinload(ProductVariant.prices),
                selectinload(Product.variants).selectinload(ProductVariant.inventory_records),
            )
        )
        all_products = list((await session.execute(prod_stmt)).scalars().unique().all())

        merchants_rows = (
            (await session.execute(select(Merchant).where(Merchant.deleted_at.is_(None))))
            .scalars()
            .all()
        )
        merchant_map = {m.id: m for m in merchants_rows}

        # 2. Execute multi-signal retrieval when query is provided
        fts_scores: dict[uuid.UUID, float] = {}
        semantic_scores: dict[uuid.UUID, float] = {}
        typesense_ranks: dict[uuid.UUID, int] = {}
        typesense_status = "not_configured"
        semantic_mode: Literal[
            "live_pgvector",
            "deterministic_fallback_pgvector",
            "unavailable_no_embeddings",
            "not_applied_browse_mode",
        ] = "not_applied_browse_mode"
        emb_provider: str | None = None
        emb_model: str | None = None
        emb_cached = False
        fallback_notices: list[str] = []

        tokens: list[str] = []
        inferred_category: str | None = None

        if cleaned_query:
            tokens = [
                tok
                for tok in re.findall(r"[a-z0-9-]+", cleaned_query.lower())
                if tok not in STOP_WORDS and not tok.isdigit()
            ]
            if not category:
                for tok in tokens:
                    if tok in CATEGORY_SYNONYMS:
                        inferred_category = CATEGORY_SYNONYMS[tok]
                        break

            # 2a. PostgreSQL FTS (using meaningful tokens when natural-language fillers exist)
            fts_query = " ".join(tokens) if tokens else cleaned_query
            fts_scores = await self._run_pg_fts(session, fts_query)

            # 2b. pgvector semantic search
            emb_res = await self._embeddings.embed_text(cleaned_query)
            emb_provider = emb_res.provider
            emb_model = emb_res.model
            emb_cached = emb_res.cached
            if emb_res.fallback_reason:
                fallback_notices.append(emb_res.fallback_reason)

            semantic_scores = await self._run_pgvector_search(session, emb_res.vector)
            if not semantic_scores:
                semantic_mode = "unavailable_no_embeddings"
                fallback_notices.append(
                    "No product embeddings in pgvector; using PostgreSQL FTS lexical ranking."
                )
            elif emb_res.mode == "live_embedding":
                semantic_mode = "live_pgvector"
            else:
                semantic_mode = "deterministic_fallback_pgvector"

            # 2c. Optional Typesense search
            ts_res = await self._typesense.search(
                query=cleaned_query,
                category=category,
                brand=brand,
                min_price=float(min_price) if min_price is not None else None,
                max_price=float(max_price) if max_price is not None else None,
                limit=50,
            )
            typesense_status = ts_res.status
            if ts_res.available:
                for hit in ts_res.hits:
                    try:
                        typesense_ranks[uuid.UUID(hit.product_id)] = hit.rank
                    except ValueError:
                        pass
            elif ts_res.status == "unavailable_fallback":
                reason = ts_res.error or "connection error"
                fallback_notices.append(
                    f"Typesense unavailable ({reason}); fell back to PostgreSQL FTS."
                )

        # Build rank maps for RRF
        lexical_score_map: dict[uuid.UUID, float] = {}
        matched_fields_map: dict[uuid.UUID, list[str]] = {}
        for prod in all_products:
            attrs_dict = {a.attribute_key: a.attribute_value for a in prod.attributes}
            cat_slug = prod.category.slug.lower() if prod.category else ""
            cat_name = prod.category.name.lower() if prod.category else ""

            score = fts_scores.get(prod.id, 0.0) * 5.0
            matched: list[str] = []
            if prod.id in fts_scores:
                matched.append("postgresql_fts")

            if tokens:
                name_low = prod.name.lower()
                brand_low = prod.brand.lower()
                desc_low = prod.description.lower()
                attr_blob = " ".join(f"{k} {v}".lower() for k, v in attrs_dict.items())
                for tok in tokens:
                    if tok in name_low:
                        score += 2.5
                        if "name" not in matched:
                            matched.append("name")
                    if tok in brand_low:
                        score += 2.5
                        if "brand" not in matched:
                            matched.append("brand")
                    if tok in attr_blob:
                        score += 1.2
                        if "attributes" not in matched:
                            matched.append("attributes")
                    elif tok in desc_low:
                        score += 0.8
                        if "description" not in matched:
                            matched.append("description")
                    if CATEGORY_SYNONYMS.get(tok) == cat_slug or tok in cat_name:
                        score += 1.0
                        if "category" not in matched:
                            matched.append("category")

            if score > 0.0:
                lexical_score_map[prod.id] = round(score, 4)
            matched_fields_map[prod.id] = matched

        lexical_ranked_ids = [
            pid for pid, _ in sorted(lexical_score_map.items(), key=lambda kv: -kv[1])
        ]
        lexical_rank_map = {pid: idx for idx, pid in enumerate(lexical_ranked_ids, start=1)}

        semantic_ranked_ids = [
            pid for pid, sim in sorted(semantic_scores.items(), key=lambda kv: -kv[1]) if sim > 0.05
        ]
        semantic_rank_map = {pid: idx for idx, pid in enumerate(semantic_ranked_ids, start=1)}

        preferred_set = {b.lower() for b in (preferred_brands or [])}

        # 3. Apply structured filters, compute best offer per product, and rank via RRF
        matched_items: list[CatalogSearchItem] = []
        cat_facet_counts: Counter[tuple[str, str]] = Counter()
        brand_facet_counts: Counter[str] = Counter()
        merchant_facet_counts: Counter[tuple[str, str]] = Counter()
        sizes_set: set[str] = set()
        prices_seen: list[Decimal] = []

        for prod in all_products:
            cat_slug = prod.category.slug.lower() if prod.category else ""
            cat_name = prod.category.name if prod.category else "General"

            # Explicit category filter (slug, name, or UUID)
            if category:
                cat_q = category.strip().lower()
                if (
                    cat_q != str(prod.category_id).lower()
                    and cat_q not in cat_slug
                    and cat_q not in cat_name.lower()
                ):
                    continue

            if brand and brand.strip().lower() not in prod.brand.lower():
                continue

            if min_rating is not None and prod.average_rating < min_rating:
                continue

            # If a query was provided, require either lexical match, strong semantic similarity,
            # inferred category match, or Typesense hit.
            lex_rank = lexical_rank_map.get(prod.id)
            sem_rank = semantic_rank_map.get(prod.id)
            sem_sim = semantic_scores.get(prod.id, 0.0)
            ts_rank = typesense_ranks.get(prod.id)

            if cleaned_query:
                has_lexical = lex_rank is not None
                has_strong_semantic = sem_sim >= 0.25
                has_typesense = ts_rank is not None
                if not (has_lexical or has_strong_semantic or has_typesense):
                    continue

            # Evaluate matching variants and merchant offers
            matching_offers: list[tuple[Decimal, int, ProductVariant, Any, Merchant]] = []
            available_sizes: list[str] = []
            for var in prod.variants:
                if not var.is_active or var.deleted_at is not None:
                    continue
                if var.size and var.size not in available_sizes:
                    available_sizes.append(var.size)
                if not _size_matches(var.size, size):
                    continue

                inv_by_m = {inv.merchant_id: inv for inv in var.inventory_records}
                for price in var.prices:
                    if not price.is_active:
                        continue
                    m_obj = merchant_map.get(price.merchant_id)
                    if m_obj is None:
                        continue
                    if merchant_id is not None and m_obj.id != merchant_id:
                        continue
                    if merchant:
                        m_q = merchant.strip().lower()
                        if m_q not in m_obj.code.lower() and m_q not in m_obj.name.lower():
                            continue
                    if min_price is not None and price.selling_price < min_price:
                        continue
                    if max_price is not None and price.selling_price > max_price:
                        continue

                    inv = inv_by_m.get(price.merchant_id)
                    avail_qty = inv.available_quantity if inv is not None else 0
                    if in_stock is True and avail_qty <= 0:
                        continue
                    matching_offers.append((price.selling_price, avail_qty, var, price, m_obj))

            if not matching_offers:
                continue

            # Prefer in-stock lowest-price offer
            matching_offers.sort(key=lambda row: (0 if row[1] > 0 else 1, row[0]))
            selling_price, avail_qty, best_var, best_price, best_merchant = matching_offers[0]
            unique_merchants = {row[4].id for row in matching_offers}

            # Facet accumulation
            cat_facet_counts[(cat_slug, cat_name)] += 1
            brand_facet_counts[prod.brand] += 1
            for row in matching_offers:
                merchant_facet_counts[(str(row[4].id), row[4].name)] += 1
            for sz in available_sizes:
                sizes_set.add(sz)
            prices_seen.append(selling_price)

            # Weighted RRF hybrid relevance calculation
            rrf_score = 0.0
            if lex_rank is not None:
                rrf_score += LEXICAL_WEIGHT / (RRF_K + lex_rank)
            if sem_rank is not None and sem_sim > 0.05:
                rrf_score += SEMANTIC_WEIGHT / (RRF_K + sem_rank)
            if ts_rank is not None:
                rrf_score += TYPESENSE_WEIGHT / (RRF_K + ts_rank)

            pref_boost = 0.008 if prod.brand.lower() in preferred_set else 0.0
            rating_signal = float(prod.average_rating) * 0.0005
            stock_signal = 0.001 if avail_qty > 0 else 0.0
            final_score = round(rrf_score + pref_boost + rating_signal + stock_signal, 6)

            matched_fields = list(matched_fields_map.get(prod.id, []))
            if sem_sim >= 0.15 and "pgvector" not in matched_fields:
                matched_fields.append("pgvector")
            if ts_rank is not None and "typesense" not in matched_fields:
                matched_fields.append("typesense")
            if size:
                matched_fields.append("size_filter")

            explanation_parts: list[str] = []
            if lex_rank is not None:
                explanation_parts.append(f"Lexical rank #{lex_rank}")
            if sem_rank is not None and sem_sim > 0.05:
                explanation_parts.append(f"pgvector similarity {sem_sim:.2f} (rank #{sem_rank})")
            if ts_rank is not None:
                explanation_parts.append(f"Typesense rank #{ts_rank}")
            if pref_boost > 0:
                explanation_parts.append(f"Preferred brand boost ({prod.brand})")
            if not explanation_parts:
                explanation_parts.append("Matched catalog filters")

            raw_attrs = {a.attribute_key: a.attribute_value for a in prod.attributes}
            norm_attrs = normalize_product_comparison_fields(
                attributes=raw_attrs,
                description=prod.description,
                gst_rate_pct=prod.gst_rate_pct,
                hsn_code=prod.hsn_code,
            )

            primary_img = next((img.image_url for img in prod.images if img.is_primary), None)
            if primary_img is None and prod.images:
                primary_img = prod.images[0].image_url

            matched_items.append(
                CatalogSearchItem(
                    product_id=prod.id,
                    variant_id=best_var.id,
                    merchant_id=best_merchant.id,
                    merchant_name=best_merchant.name,
                    merchant_integration_type=best_merchant.integration_type,
                    merchant_offer_count=len(unique_merchants),
                    slug=prod.slug,
                    name=prod.name,
                    brand=prod.brand,
                    category=cat_name,
                    category_slug=cat_slug,
                    sku=best_var.sku,
                    variant_name=best_var.variant_name,
                    size=best_var.size,
                    color=best_var.color,
                    available_sizes=available_sizes,
                    currency=best_price.currency,
                    mrp=best_price.mrp,
                    selling_price=selling_price,
                    discount_pct=best_price.discount_pct,
                    gst_rate_pct=prod.gst_rate_pct,
                    available_quantity=avail_qty,
                    in_stock=avail_qty > 0,
                    average_rating=prod.average_rating,
                    review_count=prod.review_count,
                    image_url=primary_img,
                    attributes=raw_attrs,
                    normalized_attributes=norm_attrs,
                    relevance_signals=RelevanceSignals(
                        lexical_score=lexical_score_map.get(prod.id, 0.0),
                        lexical_rank=lex_rank,
                        semantic_score=round(sem_sim, 4),
                        semantic_rank=sem_rank if sem_sim > 0.05 else None,
                        typesense_rank=ts_rank,
                        rrf_score=round(rrf_score, 6),
                        preference_boost=pref_boost,
                        final_score=final_score,
                        matched_fields=matched_fields,
                        explanation="; ".join(explanation_parts),
                    ),
                )
            )

        # 4. Sort results
        if sort_by == "price_asc":
            matched_items.sort(key=lambda x: (x.selling_price, -x.average_rating))
        elif sort_by == "price_desc":
            matched_items.sort(key=lambda x: (-x.selling_price, -x.average_rating))
        elif sort_by == "rating":
            matched_items.sort(key=lambda x: (-x.average_rating, -x.review_count, x.selling_price))
        elif sort_by == "popularity":
            matched_items.sort(
                key=lambda x: (-x.review_count, -x.average_rating, -x.available_quantity)
            )
        else:
            matched_items.sort(
                key=lambda x: (-x.relevance_signals.final_score, -x.average_rating, x.selling_price)
            )

        total = len(matched_items)
        page_items = matched_items[offset : offset + limit]
        latency_ms = int((time.perf_counter() - started) * 1000)

        facets = CatalogSearchFacets(
            categories=[
                {"slug": slug, "name": name, "count": cnt}
                for (slug, name), cnt in cat_facet_counts.most_common()
            ],
            brands=[{"name": b, "count": cnt} for b, cnt in brand_facet_counts.most_common()],
            merchants=[
                {"id": mid, "name": mname, "count": cnt}
                for (mid, mname), cnt in merchant_facet_counts.most_common()
            ],
            sizes=sorted(sizes_set),
            min_price_inr=min(prices_seen) if prices_seen else None,
            max_price_inr=max(prices_seen) if prices_seen else None,
        )

        metadata = CatalogSearchMetadata(
            query=cleaned_query,
            ranking_strategy="weighted_rrf_pg_fts_pgvector",
            lexical_engine="postgresql_fts_gin",
            semantic_mode=semantic_mode,
            embedding_provider=emb_provider,
            embedding_model=emb_model,
            embedding_cached=emb_cached,
            typesense_status=typesense_status,
            fallback_notice=" | ".join(fallback_notices) if fallback_notices else None,
            applied_filters={
                "category": category or inferred_category,
                "brand": brand,
                "merchant_id": str(merchant_id) if merchant_id else None,
                "merchant": merchant,
                "min_price": str(min_price) if min_price is not None else None,
                "max_price": str(max_price) if max_price is not None else None,
                "in_stock": in_stock,
                "size": size,
                "min_rating": str(min_rating) if min_rating is not None else None,
            },
            sort_by=sort_by,
            latency_ms=latency_ms,
        )

        return CatalogSearchResponse(
            total=total,
            limit=limit,
            offset=offset,
            items=page_items,
            facets=facets,
            search_metadata=metadata,
        )

    async def get_product_intelligence(
        self, session: AsyncSession, product_id: uuid.UUID
    ) -> ProductIntelligenceResponse:
        stmt = (
            select(Product)
            .where(Product.id == product_id, Product.deleted_at.is_(None))
            .options(
                selectinload(Product.category),
                selectinload(Product.images),
                selectinload(Product.attributes),
                selectinload(Product.reviews),
                selectinload(Product.variants).selectinload(ProductVariant.prices),
                selectinload(Product.variants).selectinload(ProductVariant.inventory_records),
            )
        )
        prod = (await session.execute(stmt)).scalar_one_or_none()
        if prod is None:
            raise NotFoundError(f"Product '{product_id}' was not found.")

        merchants_rows = (
            (await session.execute(select(Merchant).where(Merchant.deleted_at.is_(None))))
            .scalars()
            .all()
        )
        merchant_map = {m.id: m for m in merchants_rows}

        offers: list[ProductMerchantOfferDetail] = []
        for var in prod.variants:
            if not var.is_active or var.deleted_at is not None:
                continue
            inv_map = {inv.merchant_id: inv for inv in var.inventory_records}
            for price in var.prices:
                if not price.is_active:
                    continue
                m_obj = merchant_map.get(price.merchant_id)
                if m_obj is None:
                    continue
                inv = inv_map.get(price.merchant_id)
                stock_q = inv.stock_quantity if inv else 0
                avail_q = inv.available_quantity if inv else 0
                offers.append(
                    ProductMerchantOfferDetail(
                        variant_id=var.id,
                        sku=var.sku,
                        variant_name=var.variant_name,
                        size=var.size,
                        color=var.color,
                        merchant_id=m_obj.id,
                        merchant_code=m_obj.code,
                        merchant_name=m_obj.name,
                        integration_type=m_obj.integration_type,
                        currency=price.currency,
                        mrp=price.mrp,
                        selling_price=price.selling_price,
                        discount_pct=price.discount_pct,
                        stock_quantity=stock_q,
                        available_quantity=avail_q,
                        in_stock=avail_q > 0,
                        warehouse_code=inv.warehouse_code if inv else None,
                    )
                )

        offers.sort(key=lambda o: (0 if o.in_stock else 1, o.selling_price))
        raw_attrs = {a.attribute_key: a.attribute_value for a in prod.attributes}
        norm_attrs = normalize_product_comparison_fields(
            attributes=raw_attrs,
            description=prod.description,
            gst_rate_pct=prod.gst_rate_pct,
            hsn_code=prod.hsn_code,
        )

        return ProductIntelligenceResponse(
            product_id=prod.id,
            slug=prod.slug,
            name=prod.name,
            brand=prod.brand,
            category_id=prod.category_id,
            category_name=prod.category.name if prod.category else "General",
            category_slug=prod.category.slug if prod.category else "general",
            short_description=prod.short_description,
            description=prod.description,
            hsn_code=prod.hsn_code,
            gst_rate_pct=prod.gst_rate_pct,
            average_rating=prod.average_rating,
            review_count=prod.review_count,
            best_price_inr=offers[0].selling_price if offers else None,
            mrp_inr=offers[0].mrp if offers else None,
            has_embedding=prod.embedding is not None,
            embedding_provider=(prod.metadata_json or {}).get("embedding_provider"),
            images=[
                {
                    "id": str(img.id),
                    "image_url": img.image_url,
                    "alt_text": img.alt_text,
                    "is_primary": img.is_primary,
                }
                for img in sorted(prod.images, key=lambda i: i.display_order)
            ],
            raw_attributes=raw_attrs,
            normalized_comparison_fields=norm_attrs,
            offers=offers,
            reviews=[
                {
                    "id": str(r.id),
                    "rating": r.rating,
                    "title": r.title,
                    "comment": r.comment,
                    "is_verified_purchase": r.is_verified_purchase,
                    "helpful_count": r.helpful_count,
                    "created_at": r.created_at.isoformat(),
                }
                for r in prod.reviews
                if r.deleted_at is None
            ],
        )

    async def list_categories(self, session: AsyncSession) -> list[CategorySummaryItem]:
        stmt = (
            select(
                ProductCategory,
                func.count(Product.id).label("product_count"),
            )
            .outerjoin(
                Product,
                (Product.category_id == ProductCategory.id)
                & (Product.deleted_at.is_(None))
                & (Product.is_active.is_(True)),
            )
            .where(ProductCategory.deleted_at.is_(None), ProductCategory.is_active.is_(True))
            .group_by(ProductCategory.id)
            .order_by(ProductCategory.display_order.asc(), ProductCategory.name.asc())
        )
        rows = (await session.execute(stmt)).all()
        return [
            CategorySummaryItem(
                id=cat.id,
                slug=cat.slug,
                name=cat.name,
                description=cat.description,
                display_order=cat.display_order,
                product_count=int(cnt),
            )
            for cat, cnt in rows
        ]
