from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.core.errors import AppError
from app.db.session import DbSession
from app.domains.orders.repository import OrderRepository
from app.domains.orders.schemas import OrderResponse

router = APIRouter(tags=["6. Commerce Execution & MCP Hub"])


@router.get(
    "/orders/{order_id}",
    response_model=OrderResponse,
    summary="Retrieve an order by ID with items, history, shipments, returns, and refunds",
)
async def get_order(
    order_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> OrderResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    repo = OrderRepository(session)
    order = await repo.get_order_by_id(order_id)
    if effective_uid is not None and order.user_id != effective_uid:
        raise AppError(
            "You are not authorized to access this order.",
            error_code="ORDER_OWNERSHIP_DENIED",
            status_code=403,
        )
    return OrderResponse.model_validate(order)


@router.get(
    "/users/{user_id}/orders",
    response_model=list[OrderResponse],
    summary="List all orders for a given shopper",
)
async def list_user_orders(
    user_id: uuid.UUID,
    session: DbSession,
    auth: OptionalShopperAuth,
    status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[OrderResponse]:
    assert_actor_owns_user(auth, user_id)
    repo = OrderRepository(session)
    orders = await repo.list_orders_for_user(
        user_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return [OrderResponse.model_validate(o) for o in orders]
