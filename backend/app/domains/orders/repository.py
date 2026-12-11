from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError, ConflictError, NotFoundError
from app.domains.cart.models import Cart
from app.domains.catalog.models import Inventory
from app.domains.orders.models import Order, OrderItem, OrderStatusHistory
from app.domains.users.models import User, UserAddress


class OrderRepository:
    """Transaction-safe repository for Order Management operations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _order_load_options(self) -> tuple:
        return (
            selectinload(Order.items),
            selectinload(Order.status_history),
            selectinload(Order.shipments),
            selectinload(Order.returns),
            selectinload(Order.refund_requests),
        )

    async def get_order_by_id(self, order_id: uuid.UUID) -> Order:
        stmt = (
            select(Order)
            .where(Order.id == order_id, Order.deleted_at.is_(None))
            .options(*self._order_load_options())
        )
        order = (await self._session.execute(stmt)).scalar_one_or_none()
        if order is None:
            raise NotFoundError(f"Order '{order_id}' was not found.")
        return order

    async def list_orders_for_user(
        self,
        user_id: uuid.UUID,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Order]:
        user = await self._session.get(User, user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{user_id}' was not found.")

        stmt = (
            select(Order)
            .where(Order.user_id == user_id, Order.deleted_at.is_(None))
            .options(*self._order_load_options())
            .order_by(Order.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if status:
            stmt = stmt.where(Order.status == status)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def create_order_from_cart(
        self,
        *,
        cart_id: uuid.UUID,
        shipping_address_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
        notes: str | None = None,
    ) -> Order:
        """Convert an active multi-merchant cart into an Order atomically."""
        if idempotency_key:
            existing = (
                await self._session.execute(
                    select(Order)
                    .where(Order.idempotency_key == idempotency_key)
                    .options(*self._order_load_options())
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

        cart_stmt = (
            select(Cart)
            .where(Cart.id == cart_id)
            .options(selectinload(Cart.items), selectinload(Cart.applied_coupons))
            .with_for_update()
        )
        cart = (await self._session.execute(cart_stmt)).scalar_one_or_none()
        if cart is None:
            raise NotFoundError(f"Cart '{cart_id}' was not found.")
        if cart.status != "ACTIVE":
            raise AppError(
                f"Cart '{cart_id}' is in status '{cart.status}' and cannot be converted.",
                error_code="INVALID_CART_STATE",
            )
        if not cart.items:
            raise AppError("Cannot create an order from an empty cart.", error_code="EMPTY_CART")

        address_snapshot: dict[str, Any] = {}
        if shipping_address_id is not None:
            addr = await self._session.get(UserAddress, shipping_address_id)
            if addr is None or addr.user_id != cart.user_id:
                raise NotFoundError(f"Shipping address '{shipping_address_id}' was not found.")
            address_snapshot = {
                "label": addr.label,
                "recipient_name": addr.recipient_name,
                "recipient_phone": addr.recipient_phone,
                "address_line_1": addr.address_line_1,
                "address_line_2": addr.address_line_2,
                "landmark": addr.landmark,
                "city": addr.city,
                "state": addr.state,
                "pincode": addr.pincode,
                "country": addr.country,
            }

        # Reserve inventory transaction-safely with row locks.
        for item in cart.items:
            inv_stmt = (
                select(Inventory)
                .where(
                    Inventory.product_variant_id == item.product_variant_id,
                    Inventory.merchant_id == item.merchant_id,
                )
                .with_for_update()
            )
            inv = (await self._session.execute(inv_stmt)).scalar_one_or_none()
            if inv is not None:
                if item.quantity > inv.available_quantity:
                    raise AppError(
                        f"Insufficient inventory for SKU '{item.sku_snapshot}'.",
                        error_code="INSUFFICIENT_INVENTORY",
                    )
                inv.reserved_quantity += item.quantity

        order_number = f"ORD-{uuid.uuid4().hex[:10].upper()}"
        order = Order(
            order_number=order_number,
            user_id=cart.user_id,
            cart_id=cart.id,
            shipping_address_id=shipping_address_id,
            shipping_address_snapshot=address_snapshot,
            status="CREATED",
            currency=cart.currency,
            subtotal_amount=cart.subtotal_amount,
            discount_amount=cart.discount_amount,
            gst_amount=cart.gst_amount,
            delivery_charge=cart.delivery_charge,
            total_amount=cart.total_amount,
            idempotency_key=idempotency_key,
            notes=notes,
        )
        self._session.add(order)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("Duplicate order number or idempotency key.") from exc

        for item in cart.items:
            self._session.add(
                OrderItem(
                    order_id=order.id,
                    merchant_id=item.merchant_id,
                    product_id=item.product_id,
                    product_variant_id=item.product_variant_id,
                    product_name_snapshot=item.product_name_snapshot,
                    sku_snapshot=item.sku_snapshot,
                    quantity=item.quantity,
                    unit_price=item.unit_price_snapshot,
                    gst_rate_pct=item.gst_rate_pct,
                    gst_amount=item.gst_amount,
                    line_total=item.line_total,
                    currency=item.currency,
                    item_status="CREATED",
                )
            )

        self._session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=None,
                to_status="CREATED",
                changed_by_type="SYSTEM",
                reason="Order created from universal cart",
            )
        )

        cart.status = "CONVERTED"
        cart.version += 1
        await self._session.commit()
        return await self.get_order_by_id(order.id)
