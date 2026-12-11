# Hybrid Product Catalog & Search Engine

## 1. Architecture Overview

The **Hybrid Product Catalog & Search Engine** (`backend/app/modules/hybrid_catalog_search/`) provides multi-merchant CSV ingestion, normalized product intelligence, PostgreSQL Full-Text Search (FTS), `pgvector` semantic similarity search, optional Typesense integration, and weighted Reciprocal Rank Fusion (RRF) ranking — consumed by both REST APIs (`/api/v1/catalog/*`) and the LangGraph Product Discovery & Comparison agents.

```mermaid
flowchart LR
    CSV["Merchant CSV Upload\n(POST /api/v1/catalog/import)"] --> Ingest["CatalogIngestionService\n(Pydantic Validation + Per-Row SAVEPOINT)"]
    Ingest --> Norm["Normalizer\n(Brand, Slug, Size, Color, INR)"]
    Norm --> PG[("PostgreSQL 16\nproducts / variants / prices / inventory\nGIN FTS + pgvector HNSW")]
    Norm --> Emb["EmbeddingProvider\n(LiteLLM live OR deterministic fallback)"]
    Emb --> Cache[("Redis + LRU Cache\n+ products.embedding_hash")]
    Emb --> PG

    Query["User / AI Agent Search\n(GET /api/v1/catalog/search)"] --> Engine["HybridSearchEngine"]
    Engine --> FTS["PostgreSQL FTS\n(ts_rank_cd + token signals)"]
    Engine --> Vec["pgvector Cosine\n(1 - embedding <=> q_vec)"]
    Engine -. "Optional if configured" .-> TS["Typesense Adapter\n(graceful fallback)"]
    FTS --> RRF["Weighted RRF Ranker\n+ Preference Boost + Explainable Signals"]
    Vec --> RRF
    TS -.-> RRF
    RRF --> Out["Ranked Products + Facets + Transparent Metadata"]
```

---

## 2. Database Indexing Strategy

Managed via Alembic migration `f03fbee0c1b3_add_catalog_fts_and_vector_indexes.py`:
- **PostgreSQL Full-Text Search GIN Index** (`ix_products_fts_gin`): Expression index on `to_tsvector('english', coalesce(name,'') || ' ' || coalesce(brand,'') || ' ' || coalesce(short_description,'') || ' ' || coalesce(description,''))`.
- **`pgvector` HNSW Index** (`ix_products_embedding_hnsw`): Cosine-distance HNSW index (`USING hnsw (embedding vector_cosine_ops)`) over `products.embedding` (`vector(1536)`).
- **Embedding Content Hash** (`products.embedding_hash` + `ix_products_embedding_hash`): SHA-256 hash of canonical product text (`name`, `brand`, `category`, `short_description`, `description`, sorted `attributes`) preventing redundant embedding regeneration on repeat imports.

---

## 3. Embedding Generation & Caching

Implemented in `backend/app/modules/hybrid_catalog_search/embeddings.py`:
- **Live Providers (via LiteLLM)**: Configure `EMBEDDING_MODEL` (e.g., `openai/text-embedding-3-small`, `gemini/text-embedding-004`) plus provider API key (`OPENAI_API_KEY`, `GEMINI_API_KEY`, or `QWEN_API_KEY`).
- **Deterministic Local Fallback**: When `EMBEDDING_MODEL` / credentials are unset (or if a live embedding API fails), generates a deterministic L2-normalized 1536-dim hashed n-gram vector and transparently reports:
  - `search_metadata.semantic_mode = "deterministic_fallback_pgvector"`
  - `search_metadata.embedding_provider = "deterministic_local_hash"`
  - `search_metadata.fallback_notice` explaining why fallback is active.
- **Multi-Layer Caching**:
  1. Product-level content hash (`products.embedding_hash`) skips regeneration when product text is unchanged.
  2. Query-level in-memory LRU cache (512 entries) + Redis (`agentic_commerce:embedding:{sha256}`, 3600s TTL).

---

## 4. Hybrid Ranking Formula (Weighted RRF)

When a natural-language query is supplied, `HybridSearchEngine` fuses independent rankings using Weighted Reciprocal Rank Fusion (`k = 60`):

$$
\text{RRF}(p) = \frac{0.45}{60 + \text{rank}_{\text{lexical}}(p)} + \frac{0.55}{60 + \text{rank}_{\text{pgvector}}(p)} + \frac{0.25}{60 + \text{rank}_{\text{typesense}}(p)}
$$

- **Preference & Quality Adjustments**: Adds `+0.008` for user `preferred_brands`, small tie-breaking signals for `average_rating` and in-stock availability.
- **Explainable Relevance Signals**: Every hit includes `relevance_signals` (`lexical_score`, `lexical_rank`, `semantic_score`, `semantic_rank`, `typesense_rank`, `rrf_score`, `preference_boost`, `final_score`, `matched_fields`, and a human-readable `explanation`).
- **Sorting**: Supports `relevance`, `price_asc`, `price_desc`, `rating`, and `popularity`.
- **Filters**: Supports `category`, `brand`, `merchant_id` / `merchant`, `min_price`, `max_price`, `in_stock`, `size`, and `min_rating`.

---

## 5. Optional Typesense Integration

Implemented in `backend/app/modules/hybrid_catalog_search/typesense_client.py`:
- Configured via `TYPESENSE_URL`, `TYPESENSE_API_KEY`, `TYPESENSE_COLLECTION`, and `TYPESENSE_TIMEOUT_SECONDS`.
- When unconfigured, `search_metadata.typesense_status` reports `"not_configured"`.
- When configured but unreachable, logs a warning, sets `typesense_status = "unavailable_fallback"`, populates `fallback_notice`, and serves full results via PostgreSQL FTS + `pgvector`.

---

## 6. CSV Catalog Ingestion Pipeline

Implemented in `backend/app/modules/hybrid_catalog_search/ingestion.py`:
- **Required CSV Columns**: `product_slug`, `product_name`, `brand`, `category_slug`, `sku`, `variant_name`, `mrp_inr`, `selling_price_inr`, `stock_quantity`.
- **Optional Columns**: `merchant_code`, `category_name`, `size`, `color`, `gst_rate_pct`, `hsn_code`, `short_description`, `description`, `image_url`, `attributes_json`, `warehouse_code`, `warehouse_pincode`.
- **Safety & Idempotency**:
  - Each row runs inside a PostgreSQL `SAVEPOINT` (`session.begin_nested()`), so malformed rows (`selling_price_inr > mrp_inr`, negative stock, unknown merchant) never corrupt existing records or abort valid rows.
  - Products upsert by `slug`, variants by `sku`, merchant prices & inventory by `(product_variant_id, merchant_id)` — repeating an import updates prices/stock in-place without creating duplicates.
  - Every run is tracked in `catalog_import_jobs` (`RUNNING` → `COMPLETED` | `PARTIAL_SUCCESS` | `FAILED`) with full row-level error reporting.
- **Sample CSVs**:
  - `backend/data/sample_catalog_import.csv` (5 valid multi-merchant rows)
  - `backend/data/sample_catalog_invalid.csv` (1 valid + 2 invalid rows for validation testing)
