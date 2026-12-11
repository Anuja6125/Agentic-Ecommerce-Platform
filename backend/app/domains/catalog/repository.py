from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import ConflictError, NotFoundError
from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductAttribute,
    ProductCategory,
    ProductImage,
    ProductPrice,
    ProductVariant,
)
from app.domains.catalog.schemas import ProductCreateRequest


def _compute_discount_pct(mrp: Decimal, selling_price: Decimal) -> Decimal:
    if mrp <= Decimal("0.00"):
        return Decimal("0.00")
    pct = ((mrp - selling_price) / mrp) * Decimal("100")
    return pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class CatalogRepository:
    """Data-access repository for the Product Catalog domain."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_product(self, payload: ProductCreateRequest) -> Product:
        cat = await self._session.get(ProductCategory, payload.category_id)
        if cat is None or cat.deleted_at is not None:
            raise NotFoundError(f"Product category '{payload.category_id}' was not found.")

        product = Product(
            category_id=payload.category_id,
            primary_merchant_id=payload.primary_merchant_id,
            slug=payload.slug,
            name=payload.name,
            brand=payload.brand,
            short_description=payload.short_description,
            description=payload.description,
            hsn_code=payload.hsn_code,
            gst_rate_pct=payload.gst_rate_pct,
            metadata_json=payload.metadata_json,
        )
        self._session.add(product)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "A product with this slug already exists or references an invalid merchant.",
                details={"slug": payload.slug},
            ) from exc

        for image_in in payload.images:
            self._session.add(ProductImage(product_id=product.id, **image_in.model_dump()))

        for attr_in in payload.attributes:
            self._session.add(ProductAttribute(product_id=product.id, **attr_in.model_dump()))

        for var_in in payload.variants:
            variant = ProductVariant(
                product_id=product.id,
                sku=var_in.sku,
                variant_name=var_in.variant_name,
                size=var_in.size,
                color=var_in.color,
                weight_grams=var_in.weight_grams,
                barcode=var_in.barcode,
                attributes_json=var_in.attributes_json,
            )
            self._session.add(variant)
            try:
                await self._session.flush()
            except IntegrityError as exc:
                await self._session.rollback()
                raise ConflictError(
                    f"Duplicate SKU '{var_in.sku}'.",
                    details={"sku": var_in.sku},
                ) from exc

            for price_in in var_in.prices:
                self._session.add(
                    ProductPrice(
                        product_variant_id=variant.id,
                        merchant_id=price_in.merchant_id,
                        currency=price_in.currency,
                        mrp=price_in.mrp,
                        selling_price=price_in.selling_price,
                        discount_pct=_compute_discount_pct(price_in.mrp, price_in.selling_price),
                        gst_inclusive=price_in.gst_inclusive,
                    )
                )

            for inv_in in var_in.inventory:
                self._session.add(
                    Inventory(
                        product_variant_id=variant.id,
                        merchant_id=inv_in.merchant_id,
                        stock_quantity=inv_in.stock_quantity,
                        reserved_quantity=inv_in.reserved_quantity,
                        reorder_level=inv_in.reorder_level,
                        warehouse_code=inv_in.warehouse_code,
                        warehouse_pincode=inv_in.warehouse_pincode,
                    )
                )

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "Constraint violation while saving product details "
                "(duplicate attribute, price, or inventory).",
            ) from exc

        return await self.get_product_by_id(product.id)

    def _product_load_options(self) -> tuple:
        return (
            selectinload(Product.category),
            selectinload(Product.images),
            selectinload(Product.attributes),
            selectinload(Product.reviews),
            selectinload(Product.variants).selectinload(ProductVariant.prices),
            selectinload(Product.variants).selectinload(ProductVariant.inventory_records),
        )

    async def get_product_by_id(self, product_id: uuid.UUID) -> Product:
        stmt = (
            select(Product)
            .where(Product.id == product_id, Product.deleted_at.is_(None))
            .options(*self._product_load_options())
        )
        result = await self._session.execute(stmt)
        product = result.scalar_one_or_none()
        if product is None:
            raise NotFoundError(f"Product '{product_id}' was not found.")
        return product

    async def list_products(
        self,
        *,
        category_id: uuid.UUID | None = None,
        merchant_id: uuid.UUID | None = None,
        brand: str | None = None,
        search: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Product]:
        stmt = (
            select(Product)
            .where(Product.deleted_at.is_(None), Product.is_active.is_(True))
            .options(*self._product_load_options())
            .order_by(Product.created_at.desc())
        )

        if category_id is not None:
            stmt = stmt.where(Product.category_id == category_id)
        if brand:
            stmt = stmt.where(Product.brand.ilike(f"%{brand}%"))
        if search:
            pattern = f"%{search}%"
            stmt = stmt.where(
                or_(
                    Product.name.ilike(pattern),
                    Product.brand.ilike(pattern),
                    Product.description.ilike(pattern),
                )
            )

        if merchant_id is not None or min_price is not None or max_price is not None:
            price_subq = (
                select(ProductVariant.product_id)
                .join(ProductPrice, ProductPrice.product_variant_id == ProductVariant.id)
                .where(ProductPrice.is_active.is_(True))
            )
            if merchant_id is not None:
                price_subq = price_subq.where(ProductPrice.merchant_id == merchant_id)
            if min_price is not None:
                price_subq = price_subq.where(ProductPrice.selling_price >= min_price)
            if max_price is not None:
                price_subq = price_subq.where(ProductPrice.selling_price <= max_price)
            stmt = stmt.where(Product.id.in_(price_subq))

        stmt = stmt.limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return list(result.scalars().unique().all())
