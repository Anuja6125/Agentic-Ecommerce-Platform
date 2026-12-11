from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.catalog.models import Product, ProductVariant
from app.domains.users.models import User
from app.main import create_app
from app.modules.hybrid_catalog_search.embeddings import (
    EmbeddingProvider,
    normalize_product_comparison_fields,
)
from app.modules.hybrid_catalog_search.ingestion import (
    normalize_brand,
    normalize_size,
    parse_inr_decimal,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
CATALOG_TEST_DB = "agentic_commerce_catalog_test"
SAMPLE_VALID_CSV = BACKEND_DIR / "data" / "sample_catalog_import.csv"
SAMPLE_INVALID_CSV = BACKEND_DIR / "data" / "sample_catalog_invalid.csv"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


@pytest_asyncio.fixture(scope="module")
async def catalog_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, CATALOG_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(
                text(f"SELECT 1 FROM pg_database WHERE datname = '{CATALOG_TEST_DB}'")
            )
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{CATALOG_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {CATALOG_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {CATALOG_TEST_DB}"))
    await admin_engine.dispose()

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Alembic upgrade failed:\n{res.stdout}\n{res.stderr}"

    engine = create_async_engine(test_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await seed_database(session)
    await engine.dispose()

    yield test_url

    cleanup_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with cleanup_engine.connect() as conn:
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{CATALOG_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {CATALOG_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def catalog_client(catalog_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=catalog_test_db_url,
        embedding_model="",
        typesense_url="",
        typesense_api_key="",
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def catalog_session(catalog_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(catalog_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


def test_unit_normalization_and_comparison_field_extraction() -> None:
    assert normalize_brand("  boat ") == "boAt"
    assert normalize_brand("asics") == "ASICS"
    assert normalize_size("9", "footwear") == "UK 9"
    assert normalize_size("xl", "apparel") == "XL"
    assert parse_inr_decimal("₹2,499.5") == Decimal("2499.50")

    fields = normalize_product_comparison_fields(
        attributes={"Fabric": "100% Cotton", "Midsole": "ReactX"},
        description="Lightweight running shoe weighing 265g.",
        gst_rate_pct=Decimal("18.00"),
        hsn_code="640411",
    )
    assert fields["Material"] == "100% Cotton"
    assert fields["Cushioning"] == "ReactX"
    assert fields["Weight"] == "265g"
    assert fields["GST Rate"] == "18.00%"
    assert fields["HSN Code"] == "640411"


@pytest.mark.asyncio
async def test_csv_import_upsert_duplicate_prevention_and_error_isolation(
    catalog_client: AsyncClient,
    catalog_session: AsyncSession,
) -> None:
    initial_products = int(
        (await catalog_session.execute(select(func.count()).select_from(Product))).scalar_one()
    )
    assert initial_products == 30

    # 1. Multipart upload of valid sample CSV
    csv_bytes = SAMPLE_VALID_CSV.read_bytes()
    upload_res = await catalog_client.post(
        "/api/v1/catalog/import",
        files={"file": ("sample_catalog_import.csv", csv_bytes, "text/csv")},
    )
    assert upload_res.status_code == 201, upload_res.text
    job1 = upload_res.json()
    assert job1["status"] == "COMPLETED"
    assert job1["total_records"] == 5
    assert job1["processed_records"] == 5
    assert job1["failed_records"] == 0
    assert job1["created_products"] == 3
    assert job1["embeddings_generated"] >= 3

    # Verify job retrieval endpoint
    job_get = await catalog_client.get(f"/api/v1/catalog/import/{job1['job_id']}")
    assert job_get.status_code == 200
    assert job_get.json()["status"] == "COMPLETED"

    after_first = int(
        (await catalog_session.execute(select(func.count()).select_from(Product))).scalar_one()
    )
    assert after_first == 33

    # Verify normalized brand & size on imported ASICS product
    asics_var = (
        await catalog_session.execute(
            select(ProductVariant).where(ProductVariant.sku == "AS-GK31-UK8-BLU")
        )
    ).scalar_one()
    assert asics_var.size == "UK 8"
    assert asics_var.color == "Cobalt Blue"

    # 2. Re-import the exact same CSV -> updates in-place with ZERO duplicates & reuses embeddings
    reupload_res = await catalog_client.post(
        "/api/v1/catalog/import",
        json={
            "merchant_code": "bharat-electronics-ondc",
            "csv_content": SAMPLE_VALID_CSV.read_text(encoding="utf-8"),
            "source_uri": "repeat-import://sample.csv",
        },
    )
    assert reupload_res.status_code == 201, reupload_res.text
    job2 = reupload_res.json()
    assert job2["status"] == "COMPLETED"
    assert job2["created_products"] == 0
    assert job2["updated_products"] == 5
    assert job2["embeddings_reused"] == 5

    after_repeat = int(
        (await catalog_session.execute(select(func.count()).select_from(Product))).scalar_one()
    )
    assert after_repeat == 33

    # 3. Import partially invalid CSV -> valid row succeeds, invalid rows isolated & reported
    inv_res = await catalog_client.post(
        "/api/v1/catalog/import",
        files={
            "file": (
                "sample_catalog_invalid.csv",
                SAMPLE_INVALID_CSV.read_bytes(),
                "text/csv",
            )
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    job3 = inv_res.json()
    assert job3["status"] == "PARTIAL_SUCCESS"
    assert job3["processed_records"] == 1
    assert job3["failed_records"] == 2
    assert len(job3["errors"]) == 2
    assert any("selling_price_inr" in e["error"] for e in job3["errors"])
    assert any("Unknown merchant_code" in e["error"] for e in job3["errors"])

    # Invalid products were NOT inserted
    bad_prod = (
        await catalog_session.execute(select(Product).where(Product.slug == "bad-price-shoe"))
    ).scalar_one_or_none()
    assert bad_prod is None


@pytest.mark.asyncio
async def test_hybrid_search_filters_sorting_facets_and_fallback_labels(
    catalog_client: AsyncClient,
) -> None:
    # 1. Hybrid search with query + max_price + size + in_stock
    res = await catalog_client.get(
        "/api/v1/catalog/search",
        params={
            "q": "running shoes",
            "max_price": "2500",
            "size": "9",
            "in_stock": "true",
            "sort_by": "relevance",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] >= 1
    meta = body["search_metadata"]
    assert meta["ranking_strategy"] == "weighted_rrf_pg_fts_pgvector"
    assert meta["semantic_mode"] == "deterministic_fallback_pgvector"
    assert meta["typesense_status"] == "not_configured"
    assert meta["fallback_notice"] is not None

    for item in body["items"]:
        assert Decimal(item["selling_price"]) <= Decimal("2500.00")
        assert item["in_stock"] is True
        assert "9" in (item["size"] or "")
        assert item["relevance_signals"]["explanation"]
        assert item["relevance_signals"]["final_score"] > 0

    # 2. Price ascending & descending sort verification
    asc_res = await catalog_client.get(
        "/api/v1/catalog/search",
        params={"category": "footwear", "sort_by": "price_asc", "limit": 20},
    )
    assert asc_res.status_code == 200
    asc_prices = [Decimal(i["selling_price"]) for i in asc_res.json()["items"]]
    assert asc_prices == sorted(asc_prices)

    desc_res = await catalog_client.get(
        "/api/v1/catalog/search",
        params={"category": "footwear", "sort_by": "price_desc", "limit": 20},
    )
    assert desc_res.status_code == 200
    desc_prices = [Decimal(i["selling_price"]) for i in desc_res.json()["items"]]
    assert desc_prices == sorted(desc_prices, reverse=True)

    # 3. Rating & popularity sorts + min_rating filter
    rat_res = await catalog_client.get(
        "/api/v1/catalog/search",
        params={"min_rating": "4.0", "sort_by": "rating", "limit": 10},
    )
    assert rat_res.status_code == 200
    assert len(rat_res.json()["items"]) >= 5
    for item in rat_res.json()["items"]:
        assert Decimal(item["average_rating"]) >= Decimal("4.0")

    pop_res = await catalog_client.get(
        "/api/v1/catalog/search",
        params={"sort_by": "popularity", "limit": 10},
    )
    assert pop_res.status_code == 200
    assert len(pop_res.json()["items"]) >= 5

    # 4. Categories endpoint + Product intelligence detail endpoint
    cat_res = await catalog_client.get("/api/v1/catalog/categories")
    assert cat_res.status_code == 200
    cats = cat_res.json()
    assert len(cats) >= 5
    assert all(c["product_count"] > 0 for c in cats)

    first_prod_id = asc_res.json()["items"][0]["product_id"]
    detail_res = await catalog_client.get(f"/api/v1/catalog/products/{first_prod_id}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["has_embedding"] is True
    assert len(detail["offers"]) >= 2
    assert "GST Rate" in detail["normalized_comparison_fields"]


@pytest.mark.asyncio
async def test_live_embedding_mode_caching_and_graceful_fallback(
    catalog_test_db_url: str,
) -> None:
    live_settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=catalog_test_db_url,
        embedding_model="openai/text-embedding-3-small",
        openai_api_key="sk-test-embed-key",
        typesense_url="http://127.0.0.1:19999",
        typesense_api_key="test-ts-key",
        typesense_timeout_seconds=0.5,
    )

    # 1. Verify live embedding provider caches identical queries and falls back cleanly on outage
    provider = EmbeddingProvider(live_settings)
    fake_vec = [0.02] * 1536
    mock_embed = AsyncMock(return_value=SimpleNamespace(data=[{"embedding": fake_vec}]))

    with patch(
        "app.modules.hybrid_catalog_search.embeddings.litellm.aembedding",
        new=mock_embed,
    ):
        r1 = await provider.embed_text("wireless anc headphones")
        r2 = await provider.embed_text("wireless anc headphones")
    assert r1.mode == "live_embedding"
    assert r1.cached is False
    assert r2.cached is True
    assert mock_embed.await_count == 1

    # 2. Verify live hybrid search marks live_pgvector AND gracefully falls back on dead Typesense
    app = create_app(settings=live_settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            with patch(
                "app.modules.hybrid_catalog_search.embeddings.litellm.aembedding",
                new=AsyncMock(return_value=SimpleNamespace(data=[{"embedding": fake_vec}])),
            ):
                res = await ac.get("/api/v1/catalog/search", params={"q": "wireless headphones"})
            assert res.status_code == 200, res.text
            meta = res.json()["search_metadata"]
            assert meta["semantic_mode"] == "live_pgvector"
            assert meta["typesense_status"] == "unavailable_fallback"
            assert "Typesense unavailable" in (meta["fallback_notice"] or "")

            # 3. Verify embedding provider outage falls back transparently without 500
            with patch(
                "app.modules.hybrid_catalog_search.embeddings.litellm.aembedding",
                new=AsyncMock(side_effect=RuntimeError("Embedding 503 outage")),
            ):
                res_fb = await ac.get("/api/v1/catalog/search", params={"q": "cotton kurta"})
            assert res_fb.status_code == 200
            fb_meta = res_fb.json()["search_metadata"]
            assert fb_meta["semantic_mode"] == "deterministic_fallback_pgvector"
            assert "Embedding 503 outage" in (fb_meta["fallback_notice"] or "")


@pytest.mark.asyncio
async def test_agents_use_hybrid_search_and_normalized_comparison(
    catalog_client: AsyncClient,
    catalog_session: AsyncSession,
) -> None:
    user = (
        await catalog_session.execute(select(User).where(User.email == "aarav.sharma@example.in"))
    ).scalar_one()

    # Product Discovery Agent uses HybridSearchEngine and returns relevance_signals
    disc_res = await catalog_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(user.id),
            "session_id": str(uuid.uuid4()),
            "message": "I need running shoes under ₹2,500, size 9",
            "language": "en",
        },
    )
    assert disc_res.status_code == 200, disc_res.text
    disc_body = disc_res.json()
    assert disc_body["agent"] == "product_discovery"
    assert len(disc_body["products"]) >= 1
    first_prod = disc_body["products"][0]
    assert "relevance_signals" in first_prod
    assert first_prod["relevance_signals"]["final_score"] > 0

    # Product Comparison Agent returns normalized attributes (including GST Rate & Cushioning)
    cmp_res = await catalog_client.post(
        "/api/v1/agents/chat",
        json={
            "user_id": str(user.id),
            "session_id": str(uuid.uuid4()),
            "message": "Compare Nike Pegasus and Puma Velocity",
            "language": "en",
        },
    )
    assert cmp_res.status_code == 200, cmp_res.text
    cmp_body = cmp_res.json()
    assert cmp_body["agent"] == "product_comparison"
    items = cmp_body["comparison"]["items"]
    assert len(items) == 2
    assert all("GST Rate" in item["specifications"] for item in items)
