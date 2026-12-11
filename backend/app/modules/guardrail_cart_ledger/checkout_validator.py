from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFoundError
from app.db.base import utc_now
from app.domains.cart.models import Cart
from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductCategory,
    ProductPrice,
    ProductVariant,
)
from app.domains.checkout.models import InventoryReservation
from app.domains.checkout.schemas import (
    CheckoutTotalsBreakdown,
    CheckoutValidationResponse,
    MerchantCheckoutGroup,
    ValidatedCheckoutItem,
    ValidationIssue,
)
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.users.models import User, UserAddress
from app.modules.guardrail_cart_ledger.coupon_optimizer import (
    CouponOptimizationEngine,
    CouponOptimizationResult,
    PricedCartLine,
)
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    ZERO,
    calculate_item_gst,
    calculate_merchant_shipping,
    quantize_inr,
)

MAX_SINGLE_ORDER_INR = Decimal("100000.00")


async def release_expired_reservations_for_inventory(
    session: AsyncSession, inventory_ids: list[uuid.UUID]
) -> int:
    """Expire stale ACTIVE holds on specified inventory rows before checking live availability."""
    if not inventory_ids:
        return 0
    now = utc_now()
    stmt = (
        select(InventoryReservation)
        .where(
            InventoryReservation.inventory_id.in_(inventory_ids),
            InventoryReservation.status == "ACTIVE",
            InventoryReservation.expires_at <= now,
        )
        .with_for_update()
    )
    expired_rows = list((await session.execute(stmt)).scalars().all())
    if not expired_rows:
        return 0

    inv_stmt = (
        select(Inventory)
        .where(Inventory.id.in_(inventory_ids))
        .order_by(Inventory.id.asc())
        .with_for_update()
    )
    inv_map = {inv.id: inv for inv in (await session.execute(inv_stmt)).scalars().all()}

    released_count = 0
    for res in expired_rows:
        inv = inv_map.get(res.inventory_id)
        if inv is not None:
            inv.reserved_quantity = max(inv.reserved_quantity - res.quantity, 0)
        res.status = "EXPIRED"
        res.released_at = now
        released_count += 1
    await session.flush()
    return released_count


class CheckoutValidationEngine:
    """Deterministic PostgreSQL checkout validator. Never trusts frontend prices or totals."""

    def __init__(self, coupon_optimizer: CouponOptimizationEngine | None = None) -> None:
        self._coupon_optimizer = coupon_optimizer or CouponOptimizationEngine()

    async def validate(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        cart_id: uuid.UUID | None = None,
        coupon_code: str | None = None,
        coupon_codes: list[str] | None = None,
        auto_optimize_coupons: bool = False,
        strict_price_lock: bool = False,
        shipping_address_id: uuid.UUID | None = None,
        lock_for_checkout: bool = False,
    ) -> CheckoutValidationResponse:
        user = await session.get(User, user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{user_id}' was not found.")

        cart_stmt = select(Cart).options(
            selectinload(Cart.items), selectinload(Cart.applied_coupons)
        )
        if cart_id is not None:
            cart_stmt = cart_stmt.where(Cart.id == cart_id, Cart.user_id == user_id)
        else:
            cart_stmt = cart_stmt.where(Cart.user_id == user_id, Cart.status == "ACTIVE")
        if lock_for_checkout:
            cart_stmt = cart_stmt.with_for_update()

        cart = (await session.execute(cart_stmt)).scalar_one_or_none()
        if cart is None:
            raise NotFoundError(f"Active cart for user '{user_id}' was not found.")

        errors: list[ValidationIssue] = []
        warnings: list[ValidationIssue] = []

        if cart.status != "ACTIVE":
            errors.append(
                ValidationIssue(
                    code="CART_NOT_ACTIVE",
                    severity="ERROR",
                    message=f"Cart is in status '{cart.status}' and cannot proceed to checkout.",
                )
            )

        if not cart.items:
            errors.append(
                ValidationIssue(
                    code="EMPTY_CART",
                    severity="ERROR",
                    message="Your universal cart is empty.",
                )
            )

        # Shipping address resolution (requested or user's default)
        address_snapshot: dict[str, Any] = {}
        addr_obj: UserAddress | None = None
        if shipping_address_id is not None:
            addr_obj = await session.get(UserAddress, shipping_address_id)
            if addr_obj is None or addr_obj.user_id != user_id or addr_obj.deleted_at is not None:
                errors.append(
                    ValidationIssue(
                        code="INVALID_SHIPPING_ADDRESS",
                        severity="ERROR",
                        message=f"Shipping address '{shipping_address_id}' was not found.",
                    )
                )
        else:
            addr_stmt = (
                select(UserAddress)
                .where(
                    UserAddress.user_id == user_id,
                    UserAddress.deleted_at.is_(None),
                )
                .order_by(UserAddress.is_default.desc(), UserAddress.created_at.asc())
                .limit(1)
            )
            addr_obj = (await session.execute(addr_stmt)).scalar_one_or_none()

        if addr_obj is not None:
            address_snapshot = {
                "address_id": str(addr_obj.id),
                "label": addr_obj.label,
                "recipient_name": addr_obj.recipient_name,
                "recipient_phone": addr_obj.recipient_phone,
                "address_line_1": addr_obj.address_line_1,
                "address_line_2": addr_obj.address_line_2,
                "landmark": addr_obj.landmark,
                "city": addr_obj.city,
                "state": addr_obj.state,
                "pincode": addr_obj.pincode,
                "country": addr_obj.country,
            }

        now = utc_now()
        variant_ids = [i.product_variant_id for i in cart.items]
        merchant_ids = list({i.merchant_id for i in cart.items})

        # Load inventory rows (ordered deterministically when locking to prevent deadlocks)
        inv_map: dict[tuple[uuid.UUID, uuid.UUID], Inventory] = {}
        if variant_ids and merchant_ids:
            inv_stmt = (
                select(Inventory)
                .where(
                    Inventory.product_variant_id.in_(variant_ids),
                    Inventory.merchant_id.in_(merchant_ids),
                )
                .order_by(Inventory.id.asc())
            )
            if lock_for_checkout:
                inv_stmt = inv_stmt.with_for_update()
            inv_rows = list((await session.execute(inv_stmt)).scalars().all())
            await release_expired_reservations_for_inventory(session, [inv.id for inv in inv_rows])
            inv_map = {(inv.product_variant_id, inv.merchant_id): inv for inv in inv_rows}

        merchants_by_id: dict[uuid.UUID, Merchant] = {}
        settings_by_merchant: dict[uuid.UUID, MerchantSetting] = {}
        if merchant_ids:
            m_stmt = (
                select(Merchant)
                .where(Merchant.id.in_(merchant_ids))
                .options(selectinload(Merchant.settings))
            )
            for m in (await session.execute(m_stmt)).scalars().all():
                merchants_by_id[m.id] = m
                if m.settings is not None:
                    settings_by_merchant[m.id] = m.settings

        # Load product categories for scoped coupon evaluation
        cat_rows = (await session.execute(select(ProductCategory))).scalars().all()
        category_slug_by_id = {c.id: c.slug for c in cat_rows}

        grouped_items: dict[uuid.UUID, list[ValidatedCheckoutItem]] = defaultdict(list)
        priced_lines: list[PricedCartLine] = []
        price_changes_detected = False
        subtotal_total = ZERO
        taxable_total = ZERO
        gst_total = ZERO
        cgst_total = ZERO
        sgst_total = ZERO

        for item in cart.items:
            merchant = merchants_by_id.get(item.merchant_id)
            if merchant is None or merchant.deleted_at is not None or merchant.status != "ACTIVE":
                errors.append(
                    ValidationIssue(
                        code="MERCHANT_UNAVAILABLE",
                        severity="ERROR",
                        message=f"Merchant for SKU '{item.sku_snapshot}' is unavailable.",
                        item_id=item.id,
                        sku=item.sku_snapshot,
                    )
                )
                continue

            product = await session.get(Product, item.product_id)
            if product is None or product.deleted_at is not None or not product.is_active:
                errors.append(
                    ValidationIssue(
                        code="PRODUCT_UNAVAILABLE",
                        severity="ERROR",
                        message=f"Product '{item.product_name_snapshot}' is no longer available.",
                        item_id=item.id,
                        sku=item.sku_snapshot,
                    )
                )
                continue

            variant = await session.get(ProductVariant, item.product_variant_id)
            if variant is None or variant.deleted_at is not None or not variant.is_active:
                errors.append(
                    ValidationIssue(
                        code="VARIANT_UNAVAILABLE",
                        severity="ERROR",
                        message=f"SKU '{item.sku_snapshot}' is no longer available.",
                        item_id=item.id,
                        sku=item.sku_snapshot,
                    )
                )
                continue

            price_stmt = select(ProductPrice).where(
                ProductPrice.product_variant_id == variant.id,
                ProductPrice.merchant_id == merchant.id,
                ProductPrice.is_active.is_(True),
            )
            price = (await session.execute(price_stmt)).scalar_one_or_none()
            if price is None:
                errors.append(
                    ValidationIssue(
                        code="OFFER_UNAVAILABLE",
                        severity="ERROR",
                        message=(
                            f"Merchant '{merchant.name}' no longer has an active offer "
                            f"for '{product.name}'."
                        ),
                        item_id=item.id,
                        sku=variant.sku,
                    )
                )
                continue

            if price.effective_to is not None and price.effective_to < now:
                errors.append(
                    ValidationIssue(
                        code="OFFER_EXPIRED",
                        severity="ERROR",
                        message=f"The merchant price offer for SKU '{variant.sku}' has expired.",
                        item_id=item.id,
                        sku=variant.sku,
                    )
                )
                continue

            inv = inv_map.get((variant.id, merchant.id))
            avail_stock = inv.available_quantity if inv is not None else 0
            in_stock = inv is not None and item.quantity <= avail_stock
            if not in_stock:
                errors.append(
                    ValidationIssue(
                        code="INSUFFICIENT_STOCK",
                        severity="ERROR",
                        message=(
                            f"Insufficient stock for '{product.name}' ({variant.sku}): "
                            f"requested {item.quantity}, available {avail_stock}."
                        ),
                        item_id=item.id,
                        sku=variant.sku,
                        details={"requested": item.quantity, "available": avail_stock},
                    )
                )

            live_price = quantize_inr(price.selling_price)
            live_mrp = quantize_inr(price.mrp)
            price_changed = live_price != quantize_inr(item.unit_price_snapshot)
            if price_changed:
                price_changes_detected = True
                issue = ValidationIssue(
                    code="STALE_PRICE_DETECTED" if strict_price_lock else "PRICE_CHANGED",
                    severity="ERROR" if strict_price_lock else "WARNING",
                    message=(
                        f"Live price for '{product.name}' ({variant.sku}) changed from "
                        f"INR {item.unit_price_snapshot} to INR {live_price}."
                    ),
                    item_id=item.id,
                    sku=variant.sku,
                    details={
                        "previous_price_inr": str(item.unit_price_snapshot),
                        "live_price_inr": str(live_price),
                    },
                )
                if strict_price_lock:
                    errors.append(issue)
                else:
                    warnings.append(issue)

            tax_res = calculate_item_gst(
                unit_price_inr=live_price,
                quantity=item.quantity,
                gst_rate_pct=product.gst_rate_pct,
                gst_inclusive=price.gst_inclusive,
            )
            if tax_res.error_code is not None:
                errors.append(
                    ValidationIssue(
                        code=tax_res.error_code,
                        severity="ERROR",
                        message=tax_res.error_message or "Missing GST configuration.",
                        item_id=item.id,
                        sku=variant.sku,
                    )
                )
                continue

            subtotal_total += tax_res.line_total_inr
            taxable_total += tax_res.taxable_amount_inr
            gst_total += tax_res.gst_amount_inr
            cgst_total += tax_res.cgst_amount_inr
            sgst_total += tax_res.sgst_amount_inr

            cat_slug = category_slug_by_id.get(product.category_id)
            grouped_items[merchant.id].append(
                ValidatedCheckoutItem(
                    cart_item_id=item.id,
                    merchant_id=merchant.id,
                    merchant_name=merchant.name,
                    product_id=product.id,
                    product_variant_id=variant.id,
                    product_name=product.name,
                    variant_name=variant.variant_name,
                    sku=variant.sku,
                    quantity=item.quantity,
                    cart_snapshot_price_inr=quantize_inr(item.unit_price_snapshot),
                    live_unit_price_inr=live_price,
                    live_mrp_inr=live_mrp,
                    price_changed=price_changed,
                    gst_rate_pct=tax_res.gst_rate_pct,
                    gst_inclusive=tax_res.gst_inclusive,
                    taxable_amount_inr=tax_res.taxable_amount_inr,
                    gst_amount_inr=tax_res.gst_amount_inr,
                    cgst_amount_inr=tax_res.cgst_amount_inr,
                    sgst_amount_inr=tax_res.sgst_amount_inr,
                    line_total_inr=tax_res.line_total_inr,
                    available_stock=avail_stock,
                    in_stock=in_stock,
                    category_slug=cat_slug,
                    currency=price.currency,
                )
            )
            priced_lines.append(
                PricedCartLine(
                    cart_item_id=item.id,
                    merchant_id=merchant.id,
                    merchant_name=merchant.name,
                    product_id=product.id,
                    product_variant_id=variant.id,
                    category_slug=cat_slug,
                    line_total_inr=tax_res.line_total_inr,
                )
            )

        # Build multi-merchant groups + per-merchant shipping fees (no fabricated config)
        merchant_groups: list[MerchantCheckoutGroup] = []
        delivery_total = ZERO

        for m_id in sorted(grouped_items.keys(), key=lambda x: merchants_by_id[x].code):
            m_items = grouped_items[m_id]
            merchant = merchants_by_id[m_id]
            m_setting = settings_by_merchant.get(m_id)
            m_subtotal = quantize_inr(sum((i.line_total_inr for i in m_items), ZERO))
            m_taxable = quantize_inr(sum((i.taxable_amount_inr for i in m_items), ZERO))
            m_gst = quantize_inr(sum((i.gst_amount_inr for i in m_items), ZERO))
            m_cgst = quantize_inr(sum((i.cgst_amount_inr for i in m_items), ZERO))
            m_sgst = quantize_inr(sum((i.sgst_amount_inr for i in m_items), ZERO))

            ship = calculate_merchant_shipping(
                merchant=merchant,
                merchant_setting=m_setting,
                merchant_subtotal_inr=m_subtotal,
            )
            if ship.error_code is not None:
                errors.append(
                    ValidationIssue(
                        code=ship.error_code,
                        severity="ERROR",
                        message=ship.error_message or "Missing merchant shipping configuration.",
                        details={"merchant_id": str(merchant.id), "merchant_name": merchant.name},
                    )
                )
            delivery_total += ship.shipping_charge_inr

            merchant_groups.append(
                MerchantCheckoutGroup(
                    merchant_id=merchant.id,
                    merchant_code=merchant.code,
                    merchant_name=merchant.name,
                    integration_type=merchant.integration_type,
                    estimated_delivery_days=ship.estimated_delivery_label,
                    is_delivery_estimate=ship.is_estimate_only,
                    return_window_days=ship.return_window_days,
                    free_delivery_threshold_inr=ship.free_delivery_threshold_inr,
                    amount_to_free_delivery_inr=ship.amount_to_free_delivery_inr,
                    subtotal_inr=m_subtotal,
                    taxable_amount_inr=m_taxable,
                    gst_amount_inr=m_gst,
                    cgst_amount_inr=m_cgst,
                    sgst_amount_inr=m_sgst,
                    delivery_charge_inr=ship.shipping_charge_inr,
                    payable_inr=quantize_inr(m_subtotal + ship.shipping_charge_inr),
                    items=m_items,
                )
            )

        # Resolve requested coupons (single code, list, applied_coupons, or auto)
        req_codes: list[str] = []
        if coupon_codes:
            req_codes.extend(c.strip().upper() for c in coupon_codes if c and c.strip())
        if coupon_code and coupon_code.strip():
            code_u = coupon_code.strip().upper()
            if code_u not in req_codes:
                req_codes.append(code_u)
        if not req_codes and not auto_optimize_coupons and cart.applied_coupons:
            req_codes = [c.coupon_code.upper() for c in cart.applied_coupons]

        coupon_opt: CouponOptimizationResult | None = None
        discount_total = ZERO
        platform_funded_total = ZERO
        merchant_funded_total = ZERO
        applied_codes: list[str] = []

        if (req_codes or auto_optimize_coupons) and subtotal_total > ZERO:
            coupon_opt = await self._coupon_optimizer.evaluate_and_optimize(
                session,
                user_id=user_id,
                lines=priced_lines,
                delivery_charge_inr=delivery_total,
                requested_codes=req_codes,
                auto_optimize=auto_optimize_coupons,
                now=now,
            )

            # When caller explicitly requested specific coupons without auto_optimize, emit errors
            if not auto_optimize_coupons and req_codes:
                selected_set = {c.code for c in coupon_opt.selected_coupons}
                for rej in coupon_opt.rejected_coupons:
                    if rej.code in req_codes and rej.code not in selected_set:
                        errors.append(
                            ValidationIssue(
                                code=rej.reason_code,
                                severity="ERROR",
                                message=rej.reason_message,
                                details={"coupon_code": rej.code},
                            )
                        )

            discount_total = coupon_opt.total_discount_inr
            platform_funded_total = coupon_opt.total_platform_funded_inr
            merchant_funded_total = coupon_opt.total_merchant_funded_inr
            applied_codes = [c.code for c in coupon_opt.selected_coupons]

            alloc_by_merchant = {a.merchant_id: a for a in coupon_opt.merchant_allocations}
            for grp in merchant_groups:
                alloc = alloc_by_merchant.get(grp.merchant_id)
                if alloc is not None:
                    grp.discount_inr = alloc.discount_inr
                    grp.platform_funded_discount_inr = alloc.platform_funded_inr
                    grp.merchant_funded_discount_inr = alloc.merchant_funded_inr
                    grp.applied_coupon_codes = list(alloc.applied_coupon_codes)
                    grp.payable_inr = quantize_inr(
                        max(grp.subtotal_inr - grp.discount_inr + grp.delivery_charge_inr, ZERO)
                    )

        payable_total = quantize_inr(max(subtotal_total - discount_total + delivery_total, ZERO))

        if payable_total > MAX_SINGLE_ORDER_INR:
            errors.append(
                ValidationIssue(
                    code="UPI_SINGLE_ORDER_LIMIT_EXCEEDED",
                    severity="ERROR",
                    message=(
                        f"Payable total INR {payable_total} exceeds standard UPI single-order "
                        f"limit of INR {MAX_SINGLE_ORDER_INR}."
                    ),
                )
            )

        totals = CheckoutTotalsBreakdown(
            currency="INR",
            subtotal_inr=quantize_inr(subtotal_total),
            discount_inr=quantize_inr(discount_total),
            platform_funded_discount_inr=quantize_inr(platform_funded_total),
            merchant_funded_discount_inr=quantize_inr(merchant_funded_total),
            taxable_amount_inr=quantize_inr(taxable_total),
            gst_amount_inr=quantize_inr(gst_total),
            cgst_amount_inr=quantize_inr(cgst_total),
            sgst_amount_inr=quantize_inr(sgst_total),
            delivery_charge_inr=quantize_inr(delivery_total),
            payable_total_inr=payable_total,
            applied_coupon_code=applied_codes[0] if applied_codes else None,
            applied_coupon_codes=applied_codes,
            merchant_count=len(merchant_groups),
            item_count=sum(len(g.items) for g in merchant_groups),
        )

        return CheckoutValidationResponse(
            valid=len(errors) == 0,
            cart_id=cart.id,
            cart_version=cart.version,
            user_id=user_id,
            shipping_address_snapshot=address_snapshot,
            merchant_groups=merchant_groups,
            totals=totals,
            coupon_optimization=coupon_opt,
            errors=errors,
            warnings=warnings,
            price_changes_detected=price_changes_detected,
        )
