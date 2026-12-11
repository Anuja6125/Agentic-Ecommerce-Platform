from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError, ConflictError, NotFoundError
from app.domains.cart.models import (
    AppliedCoupon,
    Cart,
    CartItem,
    CartMutationIdempotency,
    Coupon,
)
from app.domains.cart.schemas import CartCreateRequest, CartItemAddRequest
from app.domains.catalog.models import Inventory, Product, ProductPrice, ProductVariant
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.users.models import User

TWO_PLACES = Decimal("0.01")
DEFAULT_FREE_DELIVERY_THRESHOLD = Decimal("499.00")
DEFAULT_DELIVERY_CHARGE = Decimal("49.00")


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class CartRepository:
    """Transaction-safe repository for multi-merchant universal cart operations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_or_create_active_cart(self, payload: CartCreateRequest) -> Cart:
        user = await self._session.get(User, payload.user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{payload.user_id}' was not found.")

        existing = await self._find_active_cart(payload.user_id)
        if existing is not None:
            if payload.session_id and existing.session_id != payload.session_id:
                existing.session_id = payload.session_id
                await self._session.commit()
                await self._session.refresh(existing)
            return existing

        cart = Cart(
            user_id=payload.user_id,
            session_id=payload.session_id,
            currency=payload.currency,
            status="ACTIVE",
        )
        self._session.add(cart)
        await self._session.commit()
        return await self.get_active_cart_by_user(payload.user_id)

    async def _find_active_cart(self, user_id: uuid.UUID, *, lock: bool = False) -> Cart | None:
        stmt = (
            select(Cart)
            .where(Cart.user_id == user_id, Cart.status == "ACTIVE")
            .options(selectinload(Cart.items), selectinload(Cart.applied_coupons))
        )
        if lock:
            stmt = stmt.with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_cart_by_user(self, user_id: uuid.UUID) -> Cart:
        cart = await self._find_active_cart(user_id)
        if cart is None:
            raise NotFoundError(f"Active cart for user '{user_id}' was not found.")
        return cart

    async def add_item(self, payload: CartItemAddRequest) -> Cart:
        user = await self._session.get(User, payload.user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{payload.user_id}' was not found.")

        if payload.idempotency_key:
            existing_idem = (
                await self._session.execute(
                    select(CartMutationIdempotency).where(
                        CartMutationIdempotency.idempotency_key == payload.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing_idem is not None:
                if existing_idem.user_id != payload.user_id:
                    raise ConflictError("Idempotency key belongs to another user.")
                return await self.get_active_cart_by_user(payload.user_id)

        merchant = await self._session.get(Merchant, payload.merchant_id)
        if merchant is None or merchant.deleted_at is not None:
            raise NotFoundError(f"Merchant '{payload.merchant_id}' was not found.")

        variant = await self._session.get(ProductVariant, payload.product_variant_id)
        if variant is None or variant.deleted_at is not None:
            raise NotFoundError(f"Product variant '{payload.product_variant_id}' was not found.")

        product = await self._session.get(Product, variant.product_id)
        if product is None or product.deleted_at is not None:
            raise NotFoundError(f"Product '{variant.product_id}' was not found.")

        price_stmt = select(ProductPrice).where(
            ProductPrice.product_variant_id == variant.id,
            ProductPrice.merchant_id == merchant.id,
            ProductPrice.is_active.is_(True),
        )
        price = (await self._session.execute(price_stmt)).scalar_one_or_none()
        if price is None:
            raise NotFoundError(
                "No active merchant price found for the requested product variant.",
                details={
                    "product_variant_id": str(variant.id),
                    "merchant_id": str(merchant.id),
                },
            )

        inv_stmt = select(Inventory).where(
            Inventory.product_variant_id == variant.id,
            Inventory.merchant_id == merchant.id,
        )
        inventory = (await self._session.execute(inv_stmt)).scalar_one_or_none()

        # Lock existing active cart or create a new one within the transaction.
        cart = await self._find_active_cart(payload.user_id, lock=True)
        if cart is None:
            cart = Cart(user_id=payload.user_id, status="ACTIVE", currency=price.currency)
            self._session.add(cart)
            await self._session.flush()
            cart = await self._find_active_cart(payload.user_id, lock=True)
            assert cart is not None

        existing_item = next(
            (
                item
                for item in cart.items
                if item.product_variant_id == variant.id and item.merchant_id == merchant.id
            ),
            None,
        )

        new_quantity = payload.quantity + (existing_item.quantity if existing_item else 0)
        if new_quantity > 50:
            raise AppError(
                "Quantity per merchant SKU cannot exceed 50 units in a single cart.",
                error_code="CART_QUANTITY_LIMIT_EXCEEDED",
            )
        if inventory is not None and new_quantity > inventory.available_quantity:
            raise AppError(
                f"Insufficient stock for SKU '{variant.sku}'. "
                f"Available: {inventory.available_quantity}.",
                error_code="INSUFFICIENT_INVENTORY",
            )

        unit_price = _quantize(price.selling_price)
        mrp = _quantize(price.mrp)
        gst_rate = product.gst_rate_pct
        gross = _quantize(unit_price * new_quantity)

        if price.gst_inclusive:
            taxable_base = gross / (Decimal("1") + (gst_rate / Decimal("100")))
            gst_amount = _quantize(gross - taxable_base)
            line_total = gross
        else:
            gst_amount = _quantize(gross * (gst_rate / Decimal("100")))
            line_total = _quantize(gross + gst_amount)

        if existing_item is not None:
            existing_item.quantity = new_quantity
            existing_item.unit_price_snapshot = unit_price
            existing_item.mrp_snapshot = mrp
            existing_item.gst_rate_pct = gst_rate
            existing_item.gst_amount = gst_amount
            existing_item.line_total = line_total
            existing_item.product_name_snapshot = product.name
            existing_item.sku_snapshot = variant.sku
        else:
            new_item = CartItem(
                cart_id=cart.id,
                merchant_id=merchant.id,
                product_id=product.id,
                product_variant_id=variant.id,
                quantity=new_quantity,
                unit_price_snapshot=unit_price,
                mrp_snapshot=mrp,
                gst_rate_pct=gst_rate,
                gst_amount=gst_amount,
                delivery_charge=Decimal("0.00"),
                line_total=line_total,
                currency=price.currency,
                product_name_snapshot=product.name,
                sku_snapshot=variant.sku,
            )
            self._session.add(new_item)
            cart.items.append(new_item)

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        if payload.idempotency_key:
            self._session.add(
                CartMutationIdempotency(
                    idempotency_key=payload.idempotency_key,
                    user_id=payload.user_id,
                    cart_id=cart.id,
                    operation="ADD_ITEM",
                    result_cart_version=cart.version,
                )
            )
        await self._session.commit()
        return await self.get_active_cart_by_user(payload.user_id)

    async def remove_item(
        self,
        item_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        expected_cart_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Cart:
        if idempotency_key:
            existing_idem = (
                await self._session.execute(
                    select(CartMutationIdempotency).where(
                        CartMutationIdempotency.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing_idem is not None:
                if user_id is not None and existing_idem.user_id != user_id:
                    raise ConflictError("Idempotency key belongs to another user.")
                return await self.get_active_cart_by_user(existing_idem.user_id)

        item = await self._session.get(CartItem, item_id)
        if item is None:
            raise NotFoundError(f"Cart item '{item_id}' was not found.")

        cart_stmt = (
            select(Cart)
            .where(Cart.id == item.cart_id)
            .options(selectinload(Cart.items), selectinload(Cart.applied_coupons))
            .with_for_update()
        )
        cart = (await self._session.execute(cart_stmt)).scalar_one_or_none()
        if cart is None:
            raise NotFoundError(f"Cart '{item.cart_id}' was not found.")
        if user_id is not None and cart.user_id != user_id:
            raise AppError(
                "You are not authorized to modify this cart.",
                error_code="CART_OWNERSHIP_DENIED",
                status_code=403,
            )
        if expected_cart_version is not None and cart.version != expected_cart_version:
            raise ConflictError(
                f"Cart version conflict: expected {expected_cart_version}, found {cart.version}.",
                details={
                    "expected_cart_version": expected_cart_version,
                    "current_cart_version": cart.version,
                },
            )

        cart.items = [i for i in cart.items if i.id != item_id]
        await self._session.delete(item)
        await self._session.flush()

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        if idempotency_key:
            self._session.add(
                CartMutationIdempotency(
                    idempotency_key=idempotency_key,
                    user_id=cart.user_id,
                    cart_id=cart.id,
                    operation="REMOVE_ITEM",
                    result_cart_version=cart.version,
                )
            )
        await self._session.commit()
        return await self.get_active_cart_by_user(cart.user_id)

    async def update_item_quantity(
        self,
        item_id: uuid.UUID,
        quantity: int,
        *,
        user_id: uuid.UUID | None = None,
        expected_cart_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Cart:
        if quantity < 1 or quantity > 50:
            raise AppError(
                "Quantity must be between 1 and 50.",
                error_code="CART_QUANTITY_LIMIT_EXCEEDED",
            )

        if idempotency_key:
            existing_idem = (
                await self._session.execute(
                    select(CartMutationIdempotency).where(
                        CartMutationIdempotency.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing_idem is not None:
                if user_id is not None and existing_idem.user_id != user_id:
                    raise ConflictError("Idempotency key belongs to another user.")
                return await self.get_active_cart_by_user(existing_idem.user_id)

        item = await self._session.get(CartItem, item_id)
        if item is None:
            raise NotFoundError(f"Cart item '{item_id}' was not found.")

        cart_stmt = (
            select(Cart)
            .where(Cart.id == item.cart_id)
            .options(selectinload(Cart.items), selectinload(Cart.applied_coupons))
            .with_for_update()
        )
        cart = (await self._session.execute(cart_stmt)).scalar_one_or_none()
        if cart is None:
            raise NotFoundError(f"Cart '{item.cart_id}' was not found.")
        if user_id is not None and cart.user_id != user_id:
            raise AppError(
                "You are not authorized to modify this cart.",
                error_code="CART_OWNERSHIP_DENIED",
                status_code=403,
            )
        if expected_cart_version is not None and cart.version != expected_cart_version:
            raise ConflictError(
                f"Cart version conflict: expected {expected_cart_version}, found {cart.version}.",
                details={
                    "expected_cart_version": expected_cart_version,
                    "current_cart_version": cart.version,
                },
            )

        inv_stmt = select(Inventory).where(
            Inventory.product_variant_id == item.product_variant_id,
            Inventory.merchant_id == item.merchant_id,
        )
        inventory = (await self._session.execute(inv_stmt)).scalar_one_or_none()
        if inventory is not None and quantity > inventory.available_quantity:
            raise AppError(
                f"Insufficient stock for SKU '{item.sku_snapshot}'. "
                f"Available: {inventory.available_quantity}.",
                error_code="INSUFFICIENT_INVENTORY",
            )

        price_stmt = select(ProductPrice).where(
            ProductPrice.product_variant_id == item.product_variant_id,
            ProductPrice.merchant_id == item.merchant_id,
            ProductPrice.is_active.is_(True),
        )
        price = (await self._session.execute(price_stmt)).scalar_one_or_none()
        gst_inclusive = price.gst_inclusive if price is not None else True

        gross = _quantize(item.unit_price_snapshot * quantity)
        if gst_inclusive:
            taxable_base = gross / (Decimal("1") + (item.gst_rate_pct / Decimal("100")))
            gst_amount = _quantize(gross - taxable_base)
            line_total = gross
        else:
            gst_amount = _quantize(gross * (item.gst_rate_pct / Decimal("100")))
            line_total = _quantize(gross + gst_amount)

        target_item = next((i for i in cart.items if i.id == item_id), item)
        target_item.quantity = quantity
        target_item.gst_amount = gst_amount
        target_item.line_total = line_total

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        if idempotency_key:
            self._session.add(
                CartMutationIdempotency(
                    idempotency_key=idempotency_key,
                    user_id=cart.user_id,
                    cart_id=cart.id,
                    operation="UPDATE_ITEM",
                    result_cart_version=cart.version,
                )
            )
        await self._session.commit()
        return await self.get_active_cart_by_user(cart.user_id)

    async def refresh_cart_prices(
        self,
        user_id: uuid.UUID,
        *,
        expected_cart_version: int | None = None,
    ) -> Cart:
        """Explicitly refresh item price snapshots to live PostgreSQL prices (never silent)."""
        cart = await self._find_active_cart(user_id, lock=True)
        if cart is None:
            raise NotFoundError(f"Active cart for user '{user_id}' was not found.")
        if expected_cart_version is not None and cart.version != expected_cart_version:
            raise ConflictError(
                f"Cart version conflict: expected {expected_cart_version}, found {cart.version}."
            )

        for item in cart.items:
            price = (
                await self._session.execute(
                    select(ProductPrice).where(
                        ProductPrice.product_variant_id == item.product_variant_id,
                        ProductPrice.merchant_id == item.merchant_id,
                        ProductPrice.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if price is None:
                continue
            product = await self._session.get(Product, item.product_id)
            gst_rate = product.gst_rate_pct if product is not None else item.gst_rate_pct
            unit_price = _quantize(price.selling_price)
            mrp = _quantize(price.mrp)
            gross = _quantize(unit_price * item.quantity)
            if price.gst_inclusive:
                taxable_base = gross / (Decimal("1") + (gst_rate / Decimal("100")))
                gst_amount = _quantize(gross - taxable_base)
                line_total = gross
            else:
                gst_amount = _quantize(gross * (gst_rate / Decimal("100")))
                line_total = _quantize(gross + gst_amount)

            item.unit_price_snapshot = unit_price
            item.mrp_snapshot = mrp
            item.gst_rate_pct = gst_rate
            item.gst_amount = gst_amount
            item.line_total = line_total

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        await self._session.commit()
        return await self.get_active_cart_by_user(user_id)

    async def replace_applied_coupons(
        self,
        user_id: uuid.UUID,
        *,
        selected_coupons: list[tuple[uuid.UUID, uuid.UUID | None, str, str, Decimal]],
        expected_cart_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Cart:
        """Persistently store validated/optimized coupons on the active cart."""
        if idempotency_key:
            existing_idem = (
                await self._session.execute(
                    select(CartMutationIdempotency).where(
                        CartMutationIdempotency.idempotency_key == idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing_idem is not None:
                if existing_idem.user_id != user_id:
                    raise ConflictError("Idempotency key belongs to another user.")
                return await self.get_active_cart_by_user(user_id)

        cart = await self._find_active_cart(user_id, lock=True)
        if cart is None:
            raise NotFoundError(f"Active cart for user '{user_id}' was not found.")
        if expected_cart_version is not None and cart.version != expected_cart_version:
            raise ConflictError(
                f"Cart version conflict: expected {expected_cart_version}, found {cart.version}."
            )

        for old in list(cart.applied_coupons):
            await self._session.delete(old)
        cart.applied_coupons.clear()
        await self._session.flush()

        for coupon_id, merchant_id, code, disc_type, disc_amt in selected_coupons:
            ac = AppliedCoupon(
                cart_id=cart.id,
                coupon_id=coupon_id,
                merchant_id=merchant_id,
                coupon_code=code,
                discount_type=disc_type,
                discount_amount=_quantize(disc_amt),
                currency=cart.currency,
            )
            self._session.add(ac)
            cart.applied_coupons.append(ac)

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        if idempotency_key:
            self._session.add(
                CartMutationIdempotency(
                    idempotency_key=idempotency_key,
                    user_id=user_id,
                    cart_id=cart.id,
                    operation="APPLY_COUPONS",
                    result_cart_version=cart.version,
                )
            )
        await self._session.commit()
        return await self.get_active_cart_by_user(user_id)

    async def apply_coupon(self, cart_id: uuid.UUID, coupon_code: str) -> Cart:
        cart_stmt = (
            select(Cart)
            .where(Cart.id == cart_id)
            .options(selectinload(Cart.items), selectinload(Cart.applied_coupons))
            .with_for_update()
        )
        cart = (await self._session.execute(cart_stmt)).scalar_one_or_none()
        if cart is None:
            raise NotFoundError(f"Cart '{cart_id}' was not found.")

        coupon_stmt = select(Coupon).where(
            Coupon.code == coupon_code.upper(), Coupon.is_active.is_(True)
        )
        coupon = (await self._session.execute(coupon_stmt)).scalar_one_or_none()
        if coupon is None:
            raise NotFoundError(f"Active coupon '{coupon_code}' was not found.")

        if cart.subtotal_amount < coupon.min_order_amount:
            raise AppError(
                f"Cart subtotal must be at least INR {coupon.min_order_amount} "
                f"to apply '{coupon.code}'.",
                error_code="COUPON_MIN_ORDER_NOT_MET",
            )

        if coupon.discount_type == "PERCENTAGE":
            raw_discount = _quantize(
                cart.subtotal_amount * (coupon.discount_value / Decimal("100"))
            )
            if coupon.max_discount_amount is not None:
                discount_amount = min(raw_discount, coupon.max_discount_amount)
            else:
                discount_amount = raw_discount
        else:
            discount_amount = min(coupon.discount_value, cart.subtotal_amount)

        existing = next((c for c in cart.applied_coupons if c.coupon_code == coupon.code), None)
        if existing:
            existing.discount_amount = _quantize(discount_amount)
        else:
            applied = AppliedCoupon(
                cart_id=cart.id,
                coupon_id=coupon.id,
                merchant_id=coupon.merchant_id,
                coupon_code=coupon.code,
                discount_type=coupon.discount_type,
                discount_amount=_quantize(discount_amount),
                currency=coupon.currency,
            )
            self._session.add(applied)
            cart.applied_coupons.append(applied)

        await self._recalculate_cart_totals(cart)
        cart.version += 1
        await self._session.commit()
        return await self.get_active_cart_by_user(cart.user_id)

    async def _recalculate_cart_totals(self, cart: Cart) -> None:
        merchant_subtotals: dict[uuid.UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
        subtotal = Decimal("0.00")
        gst_total = Decimal("0.00")

        for item in cart.items:
            subtotal += item.line_total
            gst_total += item.gst_amount
            merchant_subtotals[item.merchant_id] += item.line_total

        delivery_total = Decimal("0.00")
        if merchant_subtotals:
            settings_stmt = select(MerchantSetting).where(
                MerchantSetting.merchant_id.in_(list(merchant_subtotals.keys()))
            )
            settings_rows = (await self._session.execute(settings_stmt)).scalars().all()
            settings_map = {row.merchant_id: row for row in settings_rows}

            for m_id, m_subtotal in merchant_subtotals.items():
                m_setting = settings_map.get(m_id)
                threshold = (
                    m_setting.free_delivery_threshold_inr
                    if m_setting
                    else DEFAULT_FREE_DELIVERY_THRESHOLD
                )
                charge = (
                    m_setting.standard_delivery_charge_inr if m_setting else DEFAULT_DELIVERY_CHARGE
                )
                merchant_delivery = Decimal("0.00") if m_subtotal >= threshold else charge
                delivery_total += merchant_delivery

                # Assign merchant delivery charge to the first item of that merchant.
                assigned = False
                for item in cart.items:
                    if item.merchant_id == m_id:
                        item.delivery_charge = (
                            merchant_delivery if not assigned else Decimal("0.00")
                        )
                        assigned = True

        discount_total = sum((c.discount_amount for c in cart.applied_coupons), Decimal("0.00"))
        discount_total = min(discount_total, subtotal)

        cart.subtotal_amount = _quantize(subtotal)
        cart.gst_amount = _quantize(gst_total)
        cart.delivery_charge = _quantize(delivery_total)
        cart.discount_amount = _quantize(discount_total)
        cart.total_amount = _quantize(
            max(subtotal - discount_total + delivery_total, Decimal("0.00"))
        )
