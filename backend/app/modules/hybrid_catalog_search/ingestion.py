from __future__ import annotations

import csv
import io
import json
import re
import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFoundError
from app.db.base import utc_now
from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductAttribute,
    ProductCategory,
    ProductImage,
    ProductPrice,
    ProductVariant,
)
from app.domains.merchants.models import Merchant
from app.domains.operations.models import CatalogImportJob
from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
from app.modules.hybrid_catalog_search.search_engine import ensure_product_embedding

TWO_PLACES = Decimal("0.01")

BRAND_CANONICAL_CASING = {
    "boat": "boAt",
    "oneplus": "OnePlus",
    "levis": "Levi's",
    "levi's": "Levi's",
    "fabindia": "Fabindia",
    "nike": "Nike",
    "adidas": "Adidas",
    "puma": "Puma",
    "sony": "Sony",
    "philips": "Philips",
    "prestige": "Prestige",
    "milton": "Milton",
    "minimalist": "Minimalist",
    "skechers": "Skechers",
    "campus": "Campus",
    "asics": "ASICS",
    "decathlon": "Decathlon",
    "jbl": "JBL",
    "samsung": "Samsung",
}

REQUIRED_CSV_COLUMNS = {
    "product_slug",
    "product_name",
    "brand",
    "category_slug",
    "sku",
    "variant_name",
    "mrp_inr",
    "selling_price_inr",
    "stock_quantity",
}


def normalize_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return cleaned


def normalize_brand(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    return BRAND_CANONICAL_CASING.get(cleaned.lower(), cleaned)


def normalize_size(value: str | None, category_slug: str) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        return None
    if category_slug == "footwear" and cleaned.isdigit() and int(cleaned) <= 15:
        return f"UK {cleaned}"
    if cleaned.lower() in {"xs", "s", "m", "l", "xl", "xxl"}:
        return cleaned.upper()
    if re.match(r"^uk\s*\d{1,2}$", cleaned, flags=re.I):
        digits = re.sub(r"\D+", "", cleaned)
        return f"UK {digits}"
    return cleaned


def normalize_color(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.strip().split())
    return cleaned.title() if cleaned else None


def parse_inr_decimal(raw: Any) -> Decimal:
    if isinstance(raw, Decimal):
        val = raw
    else:
        cleaned = re.sub(r"(?:₹|rs\.?|inr|,|\s)", "", str(raw), flags=re.I)
        if not cleaned:
            raise ValueError("Empty INR amount")
        try:
            val = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid INR amount: {raw}") from exc
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def parse_attributes_cell(raw: str | None) -> dict[str, str]:
    if not raw or not raw.strip():
        return {}
    stripped = raw.strip()
    if stripped.startswith("{"):
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError("attributes_json must be a JSON object")
        return {
            " ".join(str(k).strip().split()): " ".join(str(v).strip().split())
            for k, v in parsed.items()
            if str(k).strip() and str(v).strip()
        }
    result: dict[str, str] = {}
    for pair in stripped.split(";"):
        if ":" in pair:
            k, v = pair.split(":", 1)
            k_clean = " ".join(k.strip().split())
            v_clean = " ".join(v.strip().split())
            if k_clean and v_clean:
                result[k_clean] = v_clean
    return result


def _discount_pct(mrp: Decimal, selling_price: Decimal) -> Decimal:
    if mrp <= Decimal("0.00"):
        return Decimal("0.00")
    return (((mrp - selling_price) / mrp) * Decimal("100")).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


class CsvCatalogRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    merchant_code: str | None = None
    product_slug: str = Field(..., min_length=2, max_length=180)
    product_name: str = Field(..., min_length=2, max_length=255)
    brand: str = Field(..., min_length=1, max_length=120)
    category_slug: str = Field(..., min_length=2, max_length=120)
    category_name: str | None = Field(default=None, max_length=120)
    sku: str = Field(..., min_length=2, max_length=100)
    variant_name: str = Field(..., min_length=1, max_length=200)
    size: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=50)
    mrp_inr: Decimal = Field(..., ge=Decimal("0.00"))
    selling_price_inr: Decimal = Field(..., ge=Decimal("0.00"))
    stock_quantity: int = Field(..., ge=0)
    gst_rate_pct: Decimal = Field(default=Decimal("18.00"), ge=Decimal("0"), le=Decimal("28"))
    hsn_code: str | None = Field(default=None, max_length=16)
    short_description: str | None = Field(default=None, max_length=500)
    description: str | None = None
    image_url: str | None = Field(default=None, max_length=1024)
    attributes: dict[str, str] = Field(default_factory=dict)
    warehouse_code: str | None = Field(default=None, max_length=64)
    warehouse_pincode: str | None = Field(default=None, max_length=12)

    @field_validator("product_slug", "category_slug", mode="before")
    @classmethod
    def _clean_slugs(cls, v: Any) -> str:
        slug = normalize_slug(str(v or ""))
        if len(slug) < 2:
            raise ValueError("Slug must contain at least 2 alphanumeric characters")
        return slug

    @field_validator("brand", mode="before")
    @classmethod
    def _clean_brand(cls, v: Any) -> str:
        return normalize_brand(str(v or ""))

    @field_validator("sku", mode="before")
    @classmethod
    def _clean_sku(cls, v: Any) -> str:
        return str(v or "").strip().upper()

    @field_validator("mrp_inr", "selling_price_inr", "gst_rate_pct", mode="before")
    @classmethod
    def _clean_money(cls, v: Any) -> Decimal:
        if v is None or str(v).strip() == "":
            return Decimal("18.00")
        return parse_inr_decimal(v)

    @model_validator(mode="after")
    def _validate_prices(self) -> CsvCatalogRow:
        if self.selling_price_inr > self.mrp_inr:
            raise ValueError(
                f"selling_price_inr ({self.selling_price_inr}) cannot exceed "
                f"mrp_inr ({self.mrp_inr})"
            )
        return self


class CatalogImportJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_id: uuid.UUID
    merchant_id: uuid.UUID
    source_type: str
    source_uri: str | None
    status: str
    total_records: int
    processed_records: int
    failed_records: int
    created_products: int = 0
    updated_products: int = 0
    embeddings_generated: int = 0
    embeddings_reused: int = 0
    errors: list[dict[str, Any]] = Field(default_factory=list)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class CatalogIngestionService:
    """Validates, normalizes, and upserts merchant CSV catalogs with per-row savepoints."""

    def __init__(self, embedding_provider: EmbeddingProvider) -> None:
        self._embeddings = embedding_provider

    async def import_csv(
        self,
        session: AsyncSession,
        *,
        csv_content: str,
        merchant_id: uuid.UUID | None = None,
        merchant_code: str | None = None,
        source_uri: str | None = None,
    ) -> CatalogImportJobResponse:
        # Resolve default merchant for the job
        default_merchant: Merchant | None = None
        if merchant_id is not None:
            default_merchant = await session.get(Merchant, merchant_id)
            if default_merchant is None or default_merchant.deleted_at is not None:
                raise NotFoundError(f"Merchant '{merchant_id}' was not found.")
        elif merchant_code:
            default_merchant = (
                await session.execute(
                    select(Merchant).where(
                        Merchant.code == merchant_code.strip(),
                        Merchant.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if default_merchant is None:
                raise NotFoundError(f"Merchant with code '{merchant_code}' was not found.")

        if not csv_content or not csv_content.strip():
            raise AppError("CSV content cannot be empty.", error_code="EMPTY_CSV_IMPORT")

        reader = csv.DictReader(io.StringIO(csv_content.strip()))
        if not reader.fieldnames:
            raise AppError("CSV header row is missing.", error_code="INVALID_CSV_HEADER")

        headers = {h.strip() for h in reader.fieldnames if h}
        missing_cols = sorted(REQUIRED_CSV_COLUMNS - headers)
        if missing_cols:
            raise AppError(
                f"CSV is missing required column(s): {', '.join(missing_cols)}",
                error_code="MISSING_CSV_COLUMNS",
                details={"missing_columns": missing_cols},
            )

        rows = list(reader)
        if default_merchant is None:
            # Infer job owner merchant from first row's merchant_code
            first_code = (rows[0].get("merchant_code") or "").strip() if rows else ""
            if first_code:
                default_merchant = (
                    await session.execute(
                        select(Merchant).where(
                            Merchant.code == first_code, Merchant.deleted_at.is_(None)
                        )
                    )
                ).scalar_one_or_none()
            if default_merchant is None:
                raise AppError(
                    "A valid merchant_id, merchant_code, or row merchant_code is required.",
                    error_code="MERCHANT_REQUIRED",
                )

        # Create job tracking record
        job = CatalogImportJob(
            merchant_id=default_merchant.id,
            source_type="CSV",
            source_uri=source_uri or "upload://catalog.csv",
            status="RUNNING",
            total_records=len(rows),
            processed_records=0,
            failed_records=0,
            error_summary_json={},
            started_at=utc_now(),
        )
        session.add(job)
        await session.flush()

        # Preload merchants by code for fast per-row resolution
        all_merchants = (
            (await session.execute(select(Merchant).where(Merchant.deleted_at.is_(None))))
            .scalars()
            .all()
        )
        merchants_by_code = {m.code: m for m in all_merchants}

        errors: list[dict[str, Any]] = []
        created_products = 0
        updated_products = 0
        embeddings_generated = 0
        embeddings_reused = 0
        processed_count = 0

        for row_num, raw_row in enumerate(rows, start=2):
            cleaned_row = {
                (k.strip() if k else ""): (v.strip() if isinstance(v, str) else v)
                for k, v in raw_row.items()
            }
            try:
                attrs_dict = parse_attributes_cell(cleaned_row.get("attributes_json"))
                validated = CsvCatalogRow(
                    merchant_code=cleaned_row.get("merchant_code") or default_merchant.code,
                    product_slug=cleaned_row.get("product_slug", ""),
                    product_name=cleaned_row.get("product_name", ""),
                    brand=cleaned_row.get("brand", ""),
                    category_slug=cleaned_row.get("category_slug", ""),
                    category_name=cleaned_row.get("category_name") or None,
                    sku=cleaned_row.get("sku", ""),
                    variant_name=cleaned_row.get("variant_name", ""),
                    size=cleaned_row.get("size") or None,
                    color=cleaned_row.get("color") or None,
                    mrp_inr=cleaned_row.get("mrp_inr", ""),
                    selling_price_inr=cleaned_row.get("selling_price_inr", ""),
                    stock_quantity=int(cleaned_row.get("stock_quantity", "")),
                    gst_rate_pct=cleaned_row.get("gst_rate_pct") or Decimal("18.00"),
                    hsn_code=cleaned_row.get("hsn_code") or None,
                    short_description=cleaned_row.get("short_description") or None,
                    description=cleaned_row.get("description") or None,
                    image_url=cleaned_row.get("image_url") or None,
                    attributes=attrs_dict,
                    warehouse_code=cleaned_row.get("warehouse_code") or None,
                    warehouse_pincode=cleaned_row.get("warehouse_pincode") or None,
                )

                target_merchant = merchants_by_code.get(
                    validated.merchant_code or default_merchant.code
                )
                if target_merchant is None:
                    raise ValueError(f"Unknown merchant_code '{validated.merchant_code}'")

                norm_size = normalize_size(validated.size, validated.category_slug)
                norm_color = normalize_color(validated.color)

                # Isolate every row inside a PostgreSQL SAVEPOINT so failures never corrupt data
                async with session.begin_nested():
                    # 1. Upsert Category
                    cat = (
                        await session.execute(
                            select(ProductCategory).where(
                                ProductCategory.slug == validated.category_slug
                            )
                        )
                    ).scalar_one_or_none()
                    if cat is None:
                        cat_title = (
                            validated.category_name
                            or validated.category_slug.replace("-", " ").title()
                        )
                        cat = ProductCategory(
                            slug=validated.category_slug,
                            name=cat_title,
                            description=f"{cat_title} products",
                            is_active=True,
                        )
                        session.add(cat)
                        await session.flush()

                    # 2. Upsert Product by slug
                    product = (
                        await session.execute(
                            select(Product).where(Product.slug == validated.product_slug)
                        )
                    ).scalar_one_or_none()
                    desc = (
                        validated.description or f"{validated.product_name} by {validated.brand}."
                    )
                    if product is None:
                        product = Product(
                            category_id=cat.id,
                            primary_merchant_id=target_merchant.id,
                            slug=validated.product_slug,
                            name=validated.product_name,
                            brand=validated.brand,
                            short_description=validated.short_description,
                            description=desc,
                            hsn_code=validated.hsn_code,
                            gst_rate_pct=validated.gst_rate_pct,
                            is_active=True,
                            metadata_json={"import_source": "csv"},
                        )
                        session.add(product)
                        await session.flush()
                        created_products += 1
                    else:
                        product.category_id = cat.id
                        product.name = validated.product_name
                        product.brand = validated.brand
                        if validated.short_description:
                            product.short_description = validated.short_description
                        product.description = desc
                        if validated.hsn_code:
                            product.hsn_code = validated.hsn_code
                        product.gst_rate_pct = validated.gst_rate_pct
                        product.deleted_at = None
                        product.is_active = True
                        updated_products += 1

                    # 3. Upsert Variant by SKU
                    variant = (
                        await session.execute(
                            select(ProductVariant).where(ProductVariant.sku == validated.sku)
                        )
                    ).scalar_one_or_none()
                    if variant is None:
                        variant = ProductVariant(
                            product_id=product.id,
                            sku=validated.sku,
                            variant_name=validated.variant_name,
                            size=norm_size,
                            color=norm_color,
                            attributes_json={
                                k: v for k, v in (("size", norm_size), ("color", norm_color)) if v
                            },
                            is_active=True,
                        )
                        session.add(variant)
                        await session.flush()
                    else:
                        variant.product_id = product.id
                        variant.variant_name = validated.variant_name
                        variant.size = norm_size
                        variant.color = norm_color
                        variant.is_active = True
                        variant.deleted_at = None

                    # 4. Upsert Merchant-Specific Price
                    price = (
                        await session.execute(
                            select(ProductPrice).where(
                                ProductPrice.product_variant_id == variant.id,
                                ProductPrice.merchant_id == target_merchant.id,
                            )
                        )
                    ).scalar_one_or_none()
                    disc = _discount_pct(validated.mrp_inr, validated.selling_price_inr)
                    if price is None:
                        session.add(
                            ProductPrice(
                                product_variant_id=variant.id,
                                merchant_id=target_merchant.id,
                                currency="INR",
                                mrp=validated.mrp_inr,
                                selling_price=validated.selling_price_inr,
                                discount_pct=disc,
                                gst_inclusive=True,
                                is_active=True,
                            )
                        )
                    else:
                        price.mrp = validated.mrp_inr
                        price.selling_price = validated.selling_price_inr
                        price.discount_pct = disc
                        price.is_active = True

                    # 5. Upsert Merchant Inventory
                    inv = (
                        await session.execute(
                            select(Inventory).where(
                                Inventory.product_variant_id == variant.id,
                                Inventory.merchant_id == target_merchant.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if inv is None:
                        session.add(
                            Inventory(
                                product_variant_id=variant.id,
                                merchant_id=target_merchant.id,
                                stock_quantity=validated.stock_quantity,
                                reserved_quantity=0,
                                reorder_level=5,
                                warehouse_code=validated.warehouse_code,
                                warehouse_pincode=validated.warehouse_pincode,
                                last_synced_at=utc_now(),
                            )
                        )
                    else:
                        if validated.stock_quantity < inv.reserved_quantity:
                            raise ValueError(
                                f"stock_quantity ({validated.stock_quantity}) cannot be less than "
                                f"currently reserved_quantity ({inv.reserved_quantity})"
                            )
                        inv.stock_quantity = validated.stock_quantity
                        if validated.warehouse_code:
                            inv.warehouse_code = validated.warehouse_code
                        if validated.warehouse_pincode:
                            inv.warehouse_pincode = validated.warehouse_pincode
                        inv.last_synced_at = utc_now()

                    # 6. Upsert Image
                    if validated.image_url:
                        existing_img = (
                            await session.execute(
                                select(ProductImage).where(
                                    ProductImage.product_id == product.id,
                                    ProductImage.image_url == validated.image_url,
                                )
                            )
                        ).scalar_one_or_none()
                        if existing_img is None:
                            session.add(
                                ProductImage(
                                    product_id=product.id,
                                    image_url=validated.image_url,
                                    alt_text=validated.product_name,
                                    display_order=0,
                                    is_primary=True,
                                )
                            )

                    # 7. Upsert Attributes
                    for attr_k, attr_v in validated.attributes.items():
                        existing_attr = (
                            await session.execute(
                                select(ProductAttribute).where(
                                    ProductAttribute.product_id == product.id,
                                    ProductAttribute.attribute_key == attr_k,
                                )
                            )
                        ).scalar_one_or_none()
                        if existing_attr is None:
                            session.add(
                                ProductAttribute(
                                    product_id=product.id,
                                    attribute_key=attr_k,
                                    attribute_value=attr_v,
                                    attribute_group="Specifications",
                                    is_filterable=True,
                                )
                            )
                        else:
                            existing_attr.attribute_value = attr_v

                    # 8. Generate or reuse cached product embedding
                    all_attrs_rows = (
                        (
                            await session.execute(
                                select(ProductAttribute).where(
                                    ProductAttribute.product_id == product.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    attr_map = {a.attribute_key: a.attribute_value for a in all_attrs_rows}
                    regenerated = await ensure_product_embedding(
                        product,
                        category_name=cat.name,
                        attributes=attr_map,
                        embedding_provider=self._embeddings,
                    )
                    if regenerated:
                        embeddings_generated += 1
                    else:
                        embeddings_reused += 1

                processed_count += 1
            except Exception as exc:
                errors.append(
                    {
                        "row": row_num,
                        "sku": cleaned_row.get("sku") or None,
                        "product_slug": cleaned_row.get("product_slug") or None,
                        "error": str(exc),
                    }
                )

        failed_count = len(errors)
        if failed_count == 0:
            job_status = "COMPLETED"
        elif processed_count > 0:
            job_status = "PARTIAL_SUCCESS"
        else:
            job_status = "FAILED"

        job.status = job_status
        job.processed_records = processed_count
        job.failed_records = failed_count
        job.completed_at = utc_now()
        job.error_summary_json = {
            "errors": errors,
            "created_products": created_products,
            "updated_products": updated_products,
            "embeddings_generated": embeddings_generated,
            "embeddings_reused": embeddings_reused,
        }
        await session.commit()
        await session.refresh(job)
        return self._serialize_job(job)

    async def get_import_job(
        self, session: AsyncSession, job_id: uuid.UUID
    ) -> CatalogImportJobResponse:
        job = await session.get(CatalogImportJob, job_id)
        if job is None:
            raise NotFoundError(f"Catalog import job '{job_id}' was not found.")
        return self._serialize_job(job)

    def _serialize_job(self, job: CatalogImportJob) -> CatalogImportJobResponse:
        summary = job.error_summary_json or {}
        return CatalogImportJobResponse(
            job_id=job.id,
            merchant_id=job.merchant_id,
            source_type=job.source_type,
            source_uri=job.source_uri,
            status=job.status,
            total_records=job.total_records,
            processed_records=job.processed_records,
            failed_records=job.failed_records,
            created_products=int(summary.get("created_products", 0)),
            updated_products=int(summary.get("updated_products", 0)),
            embeddings_generated=int(summary.get("embeddings_generated", 0)),
            embeddings_reused=int(summary.get("embeddings_reused", 0)),
            errors=list(summary.get("errors", [])),
            started_at=job.started_at,
            completed_at=job.completed_at,
            created_at=job.created_at,
        )
