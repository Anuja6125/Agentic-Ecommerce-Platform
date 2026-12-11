from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.core.errors import AppError
from app.db.session import DbSession
from app.domains.cart.models import Cart
from app.domains.cart.repository import CartRepository
from app.domains.cart.schemas import (
    CartCouponApplyRequest,
    CartCouponOptimizeRequest,
    CartCreateRequest,
    CartItemAddRequest,
    CartItemUpdateRequest,
    CartRefreshPricesRequest,
    CartResponse,
)
from app.domains.checkout.schemas import CheckoutValidationResponse
from app.modules.guardrail_cart_ledger.checkout_validator import CheckoutValidationEngine
from app.modules.guardrail_cart_ledger.coupon_optimizer import CouponOptimizationResult

router = APIRouter(prefix="/cart", tags=["7. Deterministic Guardrail & Cart Ledger"])


def _serialize_cart(cart: Cart) -> CartResponse:
    response = CartResponse.model_validate(cart)
    response.merchant_count = len({item.merchant_id for item in cart.items})
    return response


@router.post(
    "",
    response_model=CartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or retrieve the active multi-merchant universal cart for a shopper",
)
async def create_cart(
    payload: CartCreateRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    assert_actor_owns_user(auth, payload.user_id)
    repo = CartRepository(session)
    cart = await repo.get_or_create_active_cart(payload)
    return _serialize_cart(cart)


@router.get(
    "/{user_id}",
    response_model=CartResponse,
    summary="Fetch a shopper's active universal cart with price snapshots, GST, and delivery",
)
async def get_user_cart(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    assert_actor_owns_user(auth, user_id)
    repo = CartRepository(session)
    cart = await repo.get_active_cart_by_user(user_id)
    return _serialize_cart(cart)


@router.get(
    "/{user_id}/summary",
    response_model=CheckoutValidationResponse,
    summary="Retrieve merchant-grouped cart with live availability, shipping, GST, and offers",
)
async def get_universal_cart_summary(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
    auto_optimize_coupons: Annotated[bool, Query()] = False,
) -> CheckoutValidationResponse:
    assert_actor_owns_user(auth, user_id)
    validator = CheckoutValidationEngine()
    return await validator.validate(
        session,
        user_id=user_id,
        auto_optimize_coupons=auto_optimize_coupons,
        lock_for_checkout=False,
    )


@router.get(
    "/{user_id}/shipping-tax-preview",
    response_model=CheckoutValidationResponse,
    summary="Preview merchant-specific shipping charges, delivery estimates, and GST breakdown",
)
async def preview_cart_shipping_tax(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CheckoutValidationResponse:
    assert_actor_owns_user(auth, user_id)
    validator = CheckoutValidationEngine()
    return await validator.validate(
        session,
        user_id=user_id,
        auto_optimize_coupons=False,
        lock_for_checkout=False,
    )


@router.post(
    "/items",
    response_model=CartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a merchant-attributed product variant to the universal cart",
)
async def add_cart_item(
    payload: CartItemAddRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    assert_actor_owns_user(auth, payload.user_id)
    repo = CartRepository(session)
    cart = await repo.add_item(payload)
    return _serialize_cart(cart)


@router.patch(
    "/items/{item_id}",
    response_model=CartResponse,
    summary="Update cart item quantity with ownership check, version guard, and idempotency",
)
async def update_cart_item(
    item_id: uuid.UUID,
    payload: CartItemUpdateRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    effective_uid = resolve_scoped_user_id(auth, payload.user_id)
    repo = CartRepository(session)
    cart = await repo.update_item_quantity(
        item_id,
        payload.quantity,
        user_id=effective_uid,
        expected_cart_version=payload.expected_cart_version,
        idempotency_key=payload.idempotency_key,
    )
    return _serialize_cart(cart)


@router.delete(
    "/items/{item_id}",
    response_model=CartResponse,
    summary="Remove a line item from the universal cart and recalculate INR totals",
)
async def delete_cart_item(
    item_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
    expected_cart_version: Annotated[int | None, Query(ge=1)] = None,
    idempotency_key: Annotated[str | None, Query(min_length=4, max_length=128)] = None,
) -> CartResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    repo = CartRepository(session)
    cart = await repo.remove_item(
        item_id,
        user_id=effective_uid,
        expected_cart_version=expected_cart_version,
        idempotency_key=idempotency_key,
    )
    return _serialize_cart(cart)


@router.post(
    "/{user_id}/refresh-prices",
    response_model=CartResponse,
    summary="Explicitly synchronize cart item snapshots to current live merchant prices",
)
async def refresh_cart_prices(
    user_id: uuid.UUID,
    payload: CartRefreshPricesRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    assert_actor_owns_user(auth, user_id)
    repo = CartRepository(session)
    cart = await repo.refresh_cart_prices(
        user_id, expected_cart_version=payload.expected_cart_version
    )
    return _serialize_cart(cart)


@router.post(
    "/{user_id}/coupons/optimize",
    response_model=CouponOptimizationResult,
    summary="Evaluate coupons and preview the lowest-payable valid coupon combination",
)
async def optimize_cart_coupons(
    user_id: uuid.UUID,
    payload: CartCouponOptimizeRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CouponOptimizationResult:
    assert_actor_owns_user(auth, user_id)
    validator = CheckoutValidationEngine()
    val = await validator.validate(
        session,
        user_id=user_id,
        coupon_codes=payload.coupon_codes or None,
        auto_optimize_coupons=payload.auto_optimize,
        lock_for_checkout=False,
    )
    if val.coupon_optimization is not None:
        return val.coupon_optimization
    return CouponOptimizationResult(
        subtotal_inr=val.totals.subtotal_inr,
        delivery_charge_inr=val.totals.delivery_charge_inr,
        original_payable_inr=val.totals.payable_total_inr,
        optimized_payable_inr=val.totals.payable_total_inr,
    )


@router.post(
    "/{user_id}/coupons/apply",
    response_model=CartResponse,
    summary="Persist validated or optimized coupon combination onto the shopper's active cart",
)
async def apply_cart_coupons(
    user_id: uuid.UUID,
    payload: CartCouponApplyRequest,
    session: DbSession,
    auth: OptionalShopperAuth,
) -> CartResponse:
    assert_actor_owns_user(auth, user_id)
    validator = CheckoutValidationEngine()
    val = await validator.validate(
        session,
        user_id=user_id,
        coupon_codes=payload.coupon_codes or None,
        auto_optimize_coupons=payload.auto_optimize,
        lock_for_checkout=False,
    )
    if not payload.auto_optimize and payload.coupon_codes and val.errors:
        raise AppError(
            "One or more requested coupons could not be applied.",
            error_code=val.errors[0].code,
            status_code=422,
            details={"errors": [e.model_dump(mode="json") for e in val.errors]},
        )

    selected = val.coupon_optimization.selected_coupons if val.coupon_optimization else []
    repo = CartRepository(session)
    cart = await repo.replace_applied_coupons(
        user_id,
        selected_coupons=[
            (c.coupon_id, c.merchant_id, c.code, c.discount_type, c.discount_inr) for c in selected
        ],
        expected_cart_version=payload.expected_cart_version,
        idempotency_key=payload.idempotency_key,
    )
    return _serialize_cart(cart)
