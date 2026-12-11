from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.catalog.models import Inventory, Product, ProductVariant
from app.domains.checkout.schemas import MerchantFulfillmentGroupRead
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.operations.models import AuditLog, Notification, SupportTicket
from app.domains.orders.models import (
    Order,
    OrderItem,
    OrderStatusHistory,
    RefundRequest,
    Return,
    Shipment,
)
from app.domains.payments.models import Payment, PaymentTransaction, PaymentWebhook, Refund
from app.domains.post_purchase.models import GrievanceCase, GrievanceEvent, OrderTrackingEvent
from app.domains.post_purchase.schemas import (
    CancelEligibilityItem,
    CancellationEligibilityResponse,
    CancelOrderRequest,
    CancelOrderResponse,
    CreateGrievanceRequest,
    CreateRefundRequest,
    CreateReturnRequest,
    GrievanceEscalateRequest,
    GrievanceEventCreateRequest,
    GrievanceEventRead,
    GrievanceListResponse,
    GrievanceRead,
    GrievanceResolveRequest,
    NotificationListResponse,
    NotificationRead,
    OrderListResponse,
    OrderSummaryRead,
    OrderTrackingResponse,
    RefundApprovalRequest,
    RefundRead,
    RefundWebhookRequest,
    RefundWebhookResponse,
    ReturnDecisionRequest,
    ReturnEligibilityItem,
    ReturnEligibilityResponse,
    ReturnListResponse,
    ReturnPickupEventRequest,
    ReturnRead,
    ShipmentTrackingRead,
    TrackingEventIngestRequest,
    TrackingEventRead,
)
from app.modules.post_purchase.adapters import (
    SIMULATED_CARRIER_DISCLAIMER,
    SIMULATED_IGM_DISCLAIMER,
    SIMULATED_REFUND_DISCLAIMER,
    LocalOndcIgmSimulator,
    LocalReversePickupSimulator,
    LocalSandboxRefundAdapter,
    LocalTrackingSimulator,
    OndcIgmAdapter,
    RefundGatewayAdapter,
    ReversePickupAdapter,
    ShipmentTrackingAdapter,
)
from app.modules.post_purchase.notifications import NotificationDispatcher

ZERO = Decimal("0.00")
TWO_DP = Decimal("0.01")


def _q(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_DP, rounding=ROUND_HALF_UP)


# Strict deterministic forward transition matrix for the 14 tracking events
ALLOWED_TRACKING_TRANSITIONS: dict[str | None, set[str]] = {
    None: {"ORDER_CONFIRMED", "PROCESSING", "CANCELLED"},
    "ORDER_CONFIRMED": {"PROCESSING", "PACKED", "DISPATCHED", "CANCELLED"},
    "PROCESSING": {"PACKED", "DISPATCHED", "CANCELLED"},
    "PACKED": {"DISPATCHED", "CANCELLED"},
    "DISPATCHED": {"OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED"},
    "OUT_FOR_DELIVERY": {"DELIVERED", "DELIVERY_FAILED"},
    "DELIVERY_FAILED": {"OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED", "RETURN_REQUESTED"},
    "DELIVERED": {"RETURN_REQUESTED"},
    "CANCELLED": {"REFUND_INITIATED", "REFUNDED"},
    "RETURN_REQUESTED": {"RETURN_PICKUP_SCHEDULED", "REFUND_INITIATED"},
    "RETURN_PICKUP_SCHEDULED": {"RETURN_IN_TRANSIT"},
    "RETURN_IN_TRANSIT": {"RETURN_RECEIVED"},
    "RETURN_RECEIVED": {"REFUND_INITIATED", "REFUNDED"},
    "REFUND_INITIATED": {"REFUNDED"},
    "REFUNDED": set(),
}

# Maps a tracking event to its shipment status (when shipment-scoped)
EVENT_TO_SHIPMENT_STATUS: dict[str, str] = {
    "ORDER_CONFIRMED": "PENDING",
    "PROCESSING": "PENDING",
    "PACKED": "PACKED",
    "DISPATCHED": "DISPATCHED",
    "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
    "DELIVERED": "DELIVERED",
    "DELIVERY_FAILED": "FAILED",
    "RETURN_RECEIVED": "RETURNED",
}

# Maps shipment-scoped tracking events that require a target shipment on multi-merchant orders
SHIPMENT_SCOPED_EVENTS: set[str] = {
    "PACKED",
    "DISPATCHED",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "DELIVERY_FAILED",
}

CANCELLABLE_ORDER_STATUSES: set[str] = {"CREATED", "PAYMENT_PENDING", "CONFIRMED", "PROCESSING"}
NON_CANCELLABLE_SHIPMENT_STATUSES: set[str] = {
    "DISPATCHED",
    "IN_TRANSIT",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
}

ALLOWED_GRIEVANCE_TRANSITIONS: dict[str, set[str]] = {
    "OPEN": {"ACKNOWLEDGED", "IN_PROGRESS", "ESCALATED", "RESOLVED", "CLOSED"},
    "ACKNOWLEDGED": {"IN_PROGRESS", "ESCALATED", "RESOLVED", "CLOSED"},
    "IN_PROGRESS": {"ESCALATED", "RESOLVED", "CLOSED"},
    "ESCALATED": {"IN_PROGRESS", "RESOLVED", "CLOSED"},
    "RESOLVED": {"ESCALATED", "CLOSED"},
    "CLOSED": set(),
}

# Configurable category SLA windows: (response_hours, resolution_hours)
IGM_SLA_WINDOWS_HOURS: dict[str, tuple[int, int]] = {
    "DELAYED_DELIVERY": (12, 48),
    "DAMAGED_PRODUCT": (24, 72),
    "MISSING_ITEM": (24, 72),
    "INCORRECT_PRODUCT": (24, 72),
    "REFUND_DELAY": (12, 48),
    "SELLER_DISPUTE": (24, 96),
    "OTHER": (24, 96),
}


class PostPurchaseError(AppError):
    """Domain error with HTTP status code and structured error code."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "POST_PURCHASE_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            error_code=error_code,
            status_code=status_code,
            details=details or {},
        )


class PostPurchaseService:
    """Deterministic post-purchase engine for tracking, cancels, returns, refunds, and IGM."""

    def __init__(
        self,
        *,
        tracking_adapter: ShipmentTrackingAdapter | None = None,
        pickup_adapter: ReversePickupAdapter | None = None,
        igm_adapter: OndcIgmAdapter | None = None,
        refund_adapter: RefundGatewayAdapter | None = None,
        notifications: NotificationDispatcher | None = None,
    ) -> None:
        self._tracking = tracking_adapter or LocalTrackingSimulator()
        self._pickup = pickup_adapter or LocalReversePickupSimulator()
        self._igm = igm_adapter or LocalOndcIgmSimulator()
        self._refund_gateway = refund_adapter or LocalSandboxRefundAdapter()
        self._notifications = notifications or NotificationDispatcher()

    @property
    def refund_gateway(self) -> RefundGatewayAdapter:
        return self._refund_gateway

    # ------------------------------------------------------------------
    # Internal Audit & Ownership Helpers
    # ------------------------------------------------------------------

    async def _write_audit(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                before_state=before_state,
                after_state=after_state,
                metadata_json=metadata or {},
            )
        )

    async def _load_order(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        for_update: bool = False,
    ) -> Order:
        stmt = (
            select(Order)
            .where(Order.id == order_id, Order.deleted_at.is_(None))
            .options(
                selectinload(Order.items),
                selectinload(Order.shipments),
                selectinload(Order.fulfillment_groups),
                selectinload(Order.status_history),
                selectinload(Order.returns),
                selectinload(Order.refund_requests),
            )
        )
        if for_update:
            stmt = stmt.with_for_update()
        order = (await session.execute(stmt)).scalar_one_or_none()
        if order is None:
            raise PostPurchaseError(
                f"Order {order_id} not found.",
                status_code=404,
                error_code="ORDER_NOT_FOUND",
            )
        if user_id is not None and order.user_id != user_id:
            raise PostPurchaseError(
                "You are not authorized to access or modify this order.",
                status_code=403,
                error_code="ORDER_OWNERSHIP_DENIED",
            )
        return order

    def _append_status_history(
        self,
        session: AsyncSession,
        *,
        order: Order,
        from_status: str | None,
        to_status: str,
        changed_by_type: str,
        changed_by_id: str | None,
        reason: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if from_status == to_status and from_status is not None:
            return
        session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=from_status,
                to_status=to_status,
                changed_by_type=changed_by_type,
                changed_by_id=changed_by_id,
                reason=reason,
                metadata_json=metadata or {},
            )
        )

    # ------------------------------------------------------------------
    # Checkout Hook: Initialize Per-Merchant Shipments + Initial Event
    # ------------------------------------------------------------------

    async def initialize_order_post_purchase(
        self,
        session: AsyncSession,
        order: Order,
        *,
        reference_id: str | None = None,
    ) -> list[Shipment]:
        """Create per-merchant shipments, ORDER_CONFIRMED tracking event, and notification."""
        items_stmt = select(OrderItem).where(OrderItem.order_id == order.id)
        items = list((await session.execute(items_stmt)).scalars().all())

        existing_shipments = list(
            (await session.execute(select(Shipment).where(Shipment.order_id == order.id)))
            .scalars()
            .all()
        )
        existing_merchant_ids = {s.merchant_id for s in existing_shipments}

        merchant_ids_ordered: list[uuid.UUID] = []
        for item in items:
            if item.merchant_id not in merchant_ids_ordered:
                merchant_ids_ordered.append(item.merchant_id)

        merchants_by_id: dict[uuid.UUID, Merchant] = {}
        if merchant_ids_ordered:
            merchants = list(
                (
                    await session.execute(
                        select(Merchant).where(Merchant.id.in_(merchant_ids_ordered))
                    )
                )
                .scalars()
                .all()
            )
            merchants_by_id = {m.id: m for m in merchants}

        created_shipments: list[Shipment] = list(existing_shipments)
        for idx, merchant_id in enumerate(merchant_ids_ordered):
            if merchant_id in existing_merchant_ids:
                continue
            merchant = merchants_by_id.get(merchant_id)
            plan = self._tracking.create_shipment_plan(
                order_number=order.order_number,
                merchant_slug=merchant.code if merchant else "merchant",
                merchant_index=idx,
            )
            shipment = Shipment(
                order_id=order.id,
                merchant_id=merchant_id,
                tracking_number=plan.tracking_number,
                carrier_name=plan.carrier_name,
                tracking_url=plan.tracking_url,
                status="PENDING",
                estimated_delivery_at=plan.estimated_delivery_at,
            )
            session.add(shipment)
            await session.flush()
            created_shipments.append(shipment)

        # Append ORDER_CONFIRMED tracking event idempotently
        confirm_key = f"order-confirmed:{order.id}"
        existing_ev = (
            await session.execute(
                select(OrderTrackingEvent).where(OrderTrackingEvent.idempotency_key == confirm_key)
            )
        ).scalar_one_or_none()
        if existing_ev is None:
            session.add(
                OrderTrackingEvent(
                    order_id=order.id,
                    shipment_id=created_shipments[0].id if len(created_shipments) == 1 else None,
                    event_type="ORDER_CONFIRMED",
                    event_source="CHECKOUT_ENGINE",
                    reference_id=reference_id or order.order_number,
                    location="Order Processing Center (Simulated)",
                    description=(
                        f"Order {order.order_number} confirmed with "
                        f"{len(created_shipments)} merchant shipment(s)."
                    ),
                    simulated=True,
                    idempotency_key=confirm_key,
                    metadata_json={
                        "shipment_count": len(created_shipments),
                        "disclaimer": SIMULATED_CARRIER_DISCLAIMER,
                    },
                    occurred_at=utc_now(),
                )
            )

        await self._notifications.dispatch_event(
            session,
            user_id=order.user_id,
            notification_type="ORDER_CONFIRMED",
            title=f"Order {order.order_number} Confirmed",
            body=(
                f"Your order {order.order_number} for ₹{order.total_amount:.2f} is confirmed "
                f"across {max(len(created_shipments), 1)} shipment(s)."
            ),
            dedup_base_key=f"ORDER_CONFIRMED:{order.id}",
            reference_type="ORDER",
            reference_id=str(order.id),
            metadata={"order_number": order.order_number, "total_amount": str(order.total_amount)},
        )
        await session.flush()
        return created_shipments

    # ------------------------------------------------------------------
    # 1. Order Listing & Tracking Lifecycle
    # ------------------------------------------------------------------

    async def list_orders(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        status: str | None = None,
        limit: int = 50,
    ) -> OrderListResponse:
        stmt = (
            select(Order)
            .where(Order.user_id == user_id, Order.deleted_at.is_(None))
            .options(selectinload(Order.items), selectinload(Order.shipments))
            .order_by(Order.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if status:
            stmt = stmt.where(Order.status == status)
        orders = list((await session.execute(stmt)).scalars().all())
        summaries = [
            OrderSummaryRead(
                id=o.id,
                order_number=o.order_number,
                user_id=o.user_id,
                status=o.status,
                currency=o.currency,
                subtotal_amount=o.subtotal_amount,
                discount_amount=o.discount_amount,
                gst_amount=o.gst_amount,
                delivery_charge=o.delivery_charge,
                total_amount=o.total_amount,
                item_count=len(o.items),
                shipment_count=len(o.shipments),
                cancelled_at=o.cancelled_at,
                delivered_at=o.delivered_at,
                created_at=o.created_at,
                updated_at=o.updated_at,
            )
            for o in orders
        ]
        return OrderListResponse(total=len(summaries), orders=summaries)

    async def get_order_fulfillment_groups(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> list[MerchantFulfillmentGroupRead]:
        order = await self._load_order(session, order_id, user_id=user_id)
        fgs = sorted(order.fulfillment_groups, key=lambda x: x.fulfillment_number)
        if not fgs:
            return []
        merchants = (
            (
                await session.execute(
                    select(Merchant).where(Merchant.id.in_([fg.merchant_id for fg in fgs]))
                )
            )
            .scalars()
            .all()
        )
        m_names = {m.id: m.name for m in merchants}
        results: list[MerchantFulfillmentGroupRead] = []
        for fg in fgs:
            dto = MerchantFulfillmentGroupRead.model_validate(fg)
            dto.merchant_name = m_names.get(fg.merchant_id)
            results.append(dto)
        return results

    async def get_order_tracking(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> OrderTrackingResponse:
        order = await self._load_order(session, order_id, user_id=user_id)

        # Ensure shipments exist for older orders
        if not order.shipments and order.items:
            await self.initialize_order_post_purchase(session, order)
            await session.commit()
            order = await self._load_order(session, order_id, user_id=user_id)

        events = list(
            (
                await session.execute(
                    select(OrderTrackingEvent)
                    .where(OrderTrackingEvent.order_id == order.id)
                    .order_by(
                        OrderTrackingEvent.occurred_at.asc(), OrderTrackingEvent.created_at.asc()
                    )
                )
            )
            .scalars()
            .all()
        )

        merchant_ids = list({s.merchant_id for s in order.shipments})
        merchants_by_id: dict[uuid.UUID, str] = {}
        if merchant_ids:
            rows = (
                await session.execute(
                    select(Merchant.id, Merchant.name).where(Merchant.id.in_(merchant_ids))
                )
            ).all()
            merchants_by_id = {r[0]: r[1] for r in rows}

        events_by_shipment: dict[uuid.UUID | None, list[TrackingEventRead]] = {}
        timeline_reads: list[TrackingEventRead] = []
        for ev in events:
            ev_read = TrackingEventRead.model_validate(ev)
            timeline_reads.append(ev_read)
            events_by_shipment.setdefault(ev.shipment_id, []).append(ev_read)

        shipment_reads: list[ShipmentTrackingRead] = []
        etas: list[datetime] = []
        for s in order.shipments:
            if s.estimated_delivery_at is not None:
                etas.append(s.estimated_delivery_at)
            shipment_reads.append(
                ShipmentTrackingRead(
                    id=s.id,
                    order_id=s.order_id,
                    merchant_id=s.merchant_id,
                    merchant_name=merchants_by_id.get(s.merchant_id),
                    tracking_number=s.tracking_number,
                    carrier_name=s.carrier_name,
                    tracking_url=s.tracking_url,
                    status=s.status,
                    shipped_at=s.shipped_at,
                    estimated_delivery_at=s.estimated_delivery_at,
                    delivered_at=s.delivered_at,
                    simulated=True,
                    disclaimer=SIMULATED_CARRIER_DISCLAIMER,
                    events=events_by_shipment.get(s.id, []),
                )
            )

        return OrderTrackingResponse(
            order_id=order.id,
            order_number=order.order_number,
            user_id=order.user_id,
            order_status=order.status,
            estimated_delivery_at=max(etas) if etas else None,
            delivered_at=order.delivered_at,
            cancelled_at=order.cancelled_at,
            simulated=True,
            disclaimer=SIMULATED_CARRIER_DISCLAIMER,
            shipments=shipment_reads,
            timeline=timeline_reads,
        )

    def _infer_current_event_for_scope(
        self,
        *,
        order: Order,
        target_shipment: Shipment | None,
        existing_events: list[OrderTrackingEvent],
    ) -> str | None:
        if target_shipment is not None:
            scoped = [e for e in existing_events if e.shipment_id == target_shipment.id]
            if scoped:
                return scoped[-1].event_type
            # Fall back to fulfillment-level order events (ignoring unrelated partial refund events)
            order_scoped = [
                e
                for e in existing_events
                if e.shipment_id is None
                and e.event_type in {"ORDER_CONFIRMED", "PROCESSING", "PACKED", "CANCELLED"}
            ]
            if order_scoped:
                return order_scoped[-1].event_type
            # Map existing shipment status if migrated from Step 2 seed
            status_map = {
                "PENDING": "ORDER_CONFIRMED",
                "PACKED": "PACKED",
                "DISPATCHED": "DISPATCHED",
                "IN_TRANSIT": "DISPATCHED",
                "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
                "DELIVERED": "DELIVERED",
                "FAILED": "DELIVERY_FAILED",
                "RETURNED": "RETURN_RECEIVED",
            }
            return status_map.get(target_shipment.status)

        if existing_events:
            return existing_events[-1].event_type
        order_map = {
            "CONFIRMED": "ORDER_CONFIRMED",
            "PROCESSING": "PROCESSING",
            "SHIPPED": "DISPATCHED",
            "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
            "DELIVERED": "DELIVERED",
            "CANCELLED": "CANCELLED",
            "RETURN_REQUESTED": "RETURN_REQUESTED",
            "RETURNED": "RETURN_RECEIVED",
            "REFUNDED": "REFUNDED",
        }
        return order_map.get(order.status)

    def _derive_order_status_from_shipments(
        self,
        order: Order,
        event_type: str,
    ) -> str:
        if event_type == "CANCELLED":
            return "CANCELLED"
        if event_type == "RETURN_REQUESTED":
            return "RETURN_REQUESTED"
        if event_type == "RETURN_RECEIVED":
            return "RETURNED"
        if event_type == "REFUNDED":
            return "REFUNDED"
        if event_type in {"RETURN_PICKUP_SCHEDULED", "RETURN_IN_TRANSIT", "REFUND_INITIATED"}:
            return order.status

        if not order.shipments:
            direct = {
                "ORDER_CONFIRMED": "CONFIRMED",
                "PROCESSING": "PROCESSING",
                "PACKED": "PROCESSING",
                "DISPATCHED": "SHIPPED",
                "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
                "DELIVERED": "DELIVERED",
                "DELIVERY_FAILED": "SHIPPED",
            }
            return direct.get(event_type, order.status)

        statuses = [s.status for s in order.shipments]
        # Only active (non-failed/non-cancelled) shipments participate in delivery completion
        cancelled_merchants = {
            fg.merchant_id
            for fg in order.fulfillment_groups
            if fg.status in {"CANCELLED", "FAILED"}
        }
        active_statuses = [
            s.status
            for s in order.shipments
            if s.merchant_id not in cancelled_merchants and s.status != "FAILED"
        ]
        if active_statuses and all(st == "DELIVERED" for st in active_statuses):
            return "DELIVERED"
        if any(st == "OUT_FOR_DELIVERY" for st in active_statuses):
            return "OUT_FOR_DELIVERY"
        if any(st in {"DISPATCHED", "IN_TRANSIT", "DELIVERED"} for st in active_statuses):
            return "SHIPPED"
        if any(st == "PACKED" for st in active_statuses) or event_type == "PROCESSING":
            return "PROCESSING"
        if event_type == "ORDER_CONFIRMED":
            return "CONFIRMED"
        if not active_statuses and statuses and all(st == "FAILED" for st in statuses):
            return "CANCELLED"
        return order.status

    async def ingest_tracking_event(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        req: TrackingEventIngestRequest,
    ) -> OrderTrackingResponse:
        order = await self._load_order(session, order_id, for_update=True)

        if req.idempotency_key:
            dup = (
                await session.execute(
                    select(OrderTrackingEvent).where(
                        OrderTrackingEvent.idempotency_key == req.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                return await self.get_order_tracking(session, order.id)

        if not order.shipments and order.items:
            await self.initialize_order_post_purchase(session, order)
            order = await self._load_order(session, order_id, for_update=True)

        target_shipment: Shipment | None = None
        if req.shipment_id is not None:
            for s in order.shipments:
                if s.id == req.shipment_id:
                    target_shipment = s
                    break
            if target_shipment is None:
                raise PostPurchaseError(
                    f"Shipment {req.shipment_id} does not belong to order {order.order_number}.",
                    status_code=404,
                    error_code="SHIPMENT_NOT_FOUND",
                )
        elif len(order.shipments) == 1 and req.event_type in SHIPMENT_SCOPED_EVENTS:
            target_shipment = order.shipments[0]
        elif len(order.shipments) > 1 and req.event_type in SHIPMENT_SCOPED_EVENTS:
            raise PostPurchaseError(
                "shipment_id is required for shipment-scoped tracking events "
                "on multi-merchant orders.",
                status_code=422,
                error_code="SHIPMENT_ID_REQUIRED",
            )

        existing_events = list(
            (
                await session.execute(
                    select(OrderTrackingEvent)
                    .where(OrderTrackingEvent.order_id == order.id)
                    .order_by(
                        OrderTrackingEvent.occurred_at.asc(), OrderTrackingEvent.created_at.asc()
                    )
                )
            )
            .scalars()
            .all()
        )
        current_event = self._infer_current_event_for_scope(
            order=order,
            target_shipment=target_shipment,
            existing_events=existing_events,
        )
        allowed = ALLOWED_TRACKING_TRANSITIONS.get(current_event, set())
        if req.event_type not in allowed:
            raise PostPurchaseError(
                f"Invalid tracking state transition from '{current_event}' to '{req.event_type}'.",
                status_code=409,
                error_code="INVALID_STATE_TRANSITION",
                details={
                    "current_event": current_event,
                    "requested_event": req.event_type,
                    "allowed_transitions": sorted(allowed),
                },
            )

        occurred_at = req.occurred_at or utc_now()
        before_order_status = order.status
        before_shipment_status = target_shipment.status if target_shipment else None

        if target_shipment is not None and req.event_type in EVENT_TO_SHIPMENT_STATUS:
            target_shipment.status = EVENT_TO_SHIPMENT_STATUS[req.event_type]
            if req.event_type == "DISPATCHED" and target_shipment.shipped_at is None:
                target_shipment.shipped_at = occurred_at
            if req.event_type == "DELIVERED":
                target_shipment.delivered_at = occurred_at
            if req.estimated_delivery_at is not None:
                target_shipment.estimated_delivery_at = req.estimated_delivery_at

        # Sync MerchantFulfillmentGroup status for targeted shipment/merchant
        fg_status_map = {
            "ORDER_CONFIRMED": "CONFIRMED",
            "PROCESSING": "PROCESSING",
            "PACKED": "PACKED",
            "DISPATCHED": "DISPATCHED",
            "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
            "DELIVERED": "DELIVERED",
            "DELIVERY_FAILED": "FAILED",
            "CANCELLED": "CANCELLED",
            "RETURN_RECEIVED": "RETURNED",
            "REFUNDED": "REFUNDED",
        }
        fg_target = fg_status_map.get(req.event_type)
        if fg_target is not None:
            for fg in order.fulfillment_groups:
                if fg.status in {"CANCELLED", "FAILED"} and fg_target != "REFUNDED":
                    continue
                if target_shipment is None or fg.merchant_id == target_shipment.merchant_id:
                    fg.status = fg_target

        new_order_status = self._derive_order_status_from_shipments(order, req.event_type)
        order.status = new_order_status
        if new_order_status == "DELIVERED" and order.delivered_at is None:
            order.delivered_at = occurred_at
        if new_order_status == "CANCELLED" and order.cancelled_at is None:
            order.cancelled_at = occurred_at

        # Sync non-cancelled order items status for the targeted shipment/merchant
        for item in order.items:
            if item.item_status == "CANCELLED":
                continue
            if target_shipment is None or item.merchant_id == target_shipment.merchant_id:
                item_target = {
                    "ORDER_CONFIRMED": "CONFIRMED",
                    "PROCESSING": "PROCESSING",
                    "PACKED": "PROCESSING",
                    "DISPATCHED": "SHIPPED",
                    "OUT_FOR_DELIVERY": "OUT_FOR_DELIVERY",
                    "DELIVERED": "DELIVERED",
                    "CANCELLED": "CANCELLED",
                    "RETURN_REQUESTED": "RETURN_REQUESTED",
                    "RETURN_RECEIVED": "RETURNED",
                    "REFUNDED": "REFUNDED",
                }.get(req.event_type)
                if item_target:
                    item.item_status = item_target

        event_meta = self._tracking.build_event_metadata(
            event_type=req.event_type,
            tracking_number=target_shipment.tracking_number if target_shipment else None,
            location=req.location,
        )
        event_meta.update(req.metadata)

        tracking_event = OrderTrackingEvent(
            order_id=order.id,
            shipment_id=target_shipment.id if target_shipment else None,
            event_type=req.event_type,
            event_source=req.event_source,
            reference_id=req.reference_id
            or (target_shipment.tracking_number if target_shipment else order.order_number),
            location=req.location or "Bengaluru Hub (Simulated)",
            description=req.description or f"Shipment event {req.event_type} recorded (simulated).",
            simulated=True,
            idempotency_key=req.idempotency_key,
            metadata_json=event_meta,
            occurred_at=occurred_at,
        )
        session.add(tracking_event)

        if new_order_status != before_order_status:
            self._append_status_history(
                session,
                order=order,
                from_status=before_order_status,
                to_status=new_order_status,
                changed_by_type="SYSTEM",
                changed_by_id=req.event_source,
                reason=req.description or f"Tracking event: {req.event_type}",
                metadata={
                    "event_type": req.event_type,
                    "shipment_id": str(target_shipment.id) if target_shipment else None,
                },
            )

        await self._write_audit(
            session,
            actor_type="SYSTEM",
            actor_id=req.event_source,
            action=f"TRACKING_{req.event_type}",
            resource_type="ORDER",
            resource_id=str(order.id),
            before_state={
                "order_status": before_order_status,
                "shipment_status": before_shipment_status,
            },
            after_state={
                "order_status": new_order_status,
                "shipment_status": target_shipment.status if target_shipment else None,
            },
            metadata={"event_type": req.event_type, "simulated": True},
        )

        # Proactive notifications for key milestone events
        notif_map = {
            "DISPATCHED": ("ORDER_DISPATCHED", f"Order {order.order_number} Dispatched"),
            "OUT_FOR_DELIVERY": (
                "OUT_FOR_DELIVERY",
                f"Order {order.order_number} Out for Delivery",
            ),
            "DELIVERED": ("DELIVERED", f"Order {order.order_number} Delivered"),
            "DELIVERY_FAILED": (
                "DELIVERY_FAILED",
                f"Delivery Attempt Failed: {order.order_number}",
            ),
        }
        if req.event_type in notif_map:
            notif_type, title = notif_map[req.event_type]
            scope_id = str(target_shipment.id) if target_shipment else str(order.id)
            await self._notifications.dispatch_event(
                session,
                user_id=order.user_id,
                notification_type=notif_type,
                title=title,
                body=(f"{title}. Location: {tracking_event.location}. (Simulated tracking update)"),
                dedup_base_key=f"{notif_type}:{order.id}:{scope_id}",
                reference_type="ORDER",
                reference_id=str(order.id),
                metadata={"event_type": req.event_type, "shipment_id": scope_id, "simulated": True},
            )

        await session.commit()
        return await self.get_order_tracking(session, order.id)

    # ------------------------------------------------------------------
    # 2. Cancellation Workflow
    # ------------------------------------------------------------------

    def _compute_item_refundable_amount(self, order: Order, item: OrderItem) -> Decimal:
        """Deterministically compute refundable INR amount for one order item."""
        if order.subtotal_amount <= ZERO:
            return _q(item.line_total)
        # If order has order-level discount not already subtracted on item.discount_amount
        item_discounts_total = sum((i.discount_amount for i in order.items), ZERO)
        unallocated_discount = max(order.discount_amount - item_discounts_total, ZERO)
        if unallocated_discount > ZERO:
            share = (
                item.line_total / sum((i.line_total for i in order.items), ZERO)
            ) * unallocated_discount
            return _q(max(item.line_total - share, ZERO))
        return _q(item.line_total)

    async def check_cancellation_eligibility(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
    ) -> CancellationEligibilityResponse:
        order = await self._load_order(session, order_id, user_id=user_id)
        shipments_by_merchant = {s.merchant_id: s for s in order.shipments}

        items_out: list[CancelEligibilityItem] = []
        eligible_items_count = 0
        cancellable_sum = ZERO

        order_globally_blocked = order.status not in CANCELLABLE_ORDER_STATUSES
        for item in order.items:
            shipment = shipments_by_merchant.get(item.merchant_id)
            if item.item_status == "CANCELLED":
                eligible = False
                reason = "Item is already cancelled."
            elif order_globally_blocked:
                eligible = False
                reason = f"Order status '{order.status}' is not eligible for cancellation."
            elif shipment is not None and shipment.status in NON_CANCELLABLE_SHIPMENT_STATUSES:
                eligible = False
                reason = (
                    f"Merchant shipment is already '{shipment.status}' and cannot be cancelled."
                )
            else:
                eligible = True
                reason = "Eligible for cancellation prior to dispatch."

            item_refund = self._compute_item_refundable_amount(order, item) if eligible else ZERO
            if eligible:
                eligible_items_count += 1
                cancellable_sum += item_refund

            items_out.append(
                CancelEligibilityItem(
                    order_item_id=item.id,
                    product_name=item.product_name_snapshot,
                    sku=item.sku_snapshot,
                    quantity=item.quantity,
                    item_status=item.item_status,
                    eligible=eligible,
                    refundable_amount=item_refund,
                    reason=reason,
                )
            )

        all_items_eligible = eligible_items_count == len(order.items) and len(order.items) > 0
        cancellable_total = (
            _q(order.total_amount)
            if all_items_eligible
            else _q(min(cancellable_sum, order.total_amount))
        )
        overall_eligible = eligible_items_count > 0
        if overall_eligible:
            overall_reason = (
                "Full order eligible for cancellation."
                if all_items_eligible
                else (
                    f"{eligible_items_count} of {len(order.items)} "
                    "item(s) eligible for cancellation."
                )
            )
        else:
            overall_reason = (
                f"Order cannot be cancelled in status '{order.status}'."
                if order_globally_blocked
                else "No remaining items are eligible for cancellation."
            )

        return CancellationEligibilityResponse(
            order_id=order.id,
            order_number=order.order_number,
            order_status=order.status,
            eligible=overall_eligible,
            reason=overall_reason,
            cancellable_amount=cancellable_total,
            currency=order.currency,
            items=items_out,
        )

    async def cancel_order(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        req: CancelOrderRequest,
    ) -> CancelOrderResponse:
        order = await self._load_order(session, order_id, user_id=req.user_id, for_update=True)

        # Idempotency check
        if req.idempotency_key and order.cancel_idempotency_key == req.idempotency_key:
            cancelled_ids = [i.id for i in order.items if i.item_status == "CANCELLED"]
            scope = "FULL" if order.status == "CANCELLED" else "PARTIAL"
            refundable = (
                _q(order.total_amount)
                if scope == "FULL"
                else _q(
                    sum(
                        (
                            self._compute_item_refundable_amount(order, i)
                            for i in order.items
                            if i.item_status == "CANCELLED"
                        ),
                        ZERO,
                    )
                )
            )
            return CancelOrderResponse(
                order_id=order.id,
                order_number=order.order_number,
                order_status=order.status,
                cancellation_scope=scope,
                cancelled_item_ids=cancelled_ids,
                refundable_amount=refundable,
                currency=order.currency,
                inventory_released_units=0,
                payment_refunded=False,
                refund_note=(
                    "Idempotent replay: cancellation was already recorded. "
                    "Payment is NOT automatically marked refunded; initiate refund separately."
                ),
                cancellation_reference=f"CANC-{order.order_number}",
                idempotency_replayed=True,
            )

        if order.status == "CANCELLED":
            raise PostPurchaseError(
                f"Order {order.order_number} is already cancelled.",
                status_code=409,
                error_code="ORDER_ALREADY_CANCELLED",
            )
        partial_item_allowed = CANCELLABLE_ORDER_STATUSES | {"SHIPPED", "OUT_FOR_DELIVERY"}
        if req.order_item_ids:
            if order.status not in partial_item_allowed:
                raise PostPurchaseError(
                    f"Order {order.order_number} cannot be cancelled in status '{order.status}'.",
                    status_code=409,
                    error_code="CANCELLATION_INELIGIBLE",
                )
        elif order.status not in CANCELLABLE_ORDER_STATUSES:
            raise PostPurchaseError(
                f"Order {order.order_number} cannot be cancelled in status '{order.status}'.",
                status_code=409,
                error_code="CANCELLATION_INELIGIBLE",
            )

        shipments_by_merchant = {s.merchant_id: s for s in order.shipments}
        active_items = [i for i in order.items if i.item_status != "CANCELLED"]
        if not active_items:
            raise PostPurchaseError(
                "No active items remain to cancel.",
                status_code=409,
                error_code="ORDER_ALREADY_CANCELLED",
            )

        if req.order_item_ids:
            requested_set = set(req.order_item_ids)
            target_items = [i for i in active_items if i.id in requested_set]
            if len(target_items) != len(requested_set):
                raise PostPurchaseError(
                    "One or more order_item_ids do not exist or are already cancelled.",
                    status_code=422,
                    error_code="INVALID_CANCEL_ITEMS",
                )
        else:
            target_items = active_items

        for item in target_items:
            shipment = shipments_by_merchant.get(item.merchant_id)
            if shipment is not None and shipment.status in NON_CANCELLABLE_SHIPMENT_STATUSES:
                raise PostPurchaseError(
                    f"Item '{item.product_name_snapshot}' cannot be cancelled because shipment "
                    f"is already '{shipment.status}'.",
                    status_code=409,
                    error_code="SHIPMENT_ALREADY_DISPATCHED",
                )

        is_full_cancel = len(target_items) == len(active_items) and len(active_items) == len(
            order.items
        )
        all_now_cancelled = len(target_items) == len(active_items)

        # Compute deterministic refundable amount
        if is_full_cancel:
            refundable_amount = _q(order.total_amount)
        else:
            refundable_amount = _q(
                min(
                    sum(
                        (self._compute_item_refundable_amount(order, i) for i in target_items), ZERO
                    ),
                    order.total_amount,
                )
            )

        # Release inventory safely with row locks
        released_units = 0
        for item in target_items:
            inv_stmt = (
                select(Inventory)
                .where(
                    Inventory.product_variant_id == item.product_variant_id,
                    Inventory.merchant_id == item.merchant_id,
                )
                .with_for_update()
                .limit(1)
            )
            inv = (await session.execute(inv_stmt)).scalar_one_or_none()
            if inv is not None:
                inv.stock_quantity += item.quantity
                released_units += item.quantity
            item.item_status = "CANCELLED"

        before_status = order.status
        now = utc_now()
        # Sync child MerchantFulfillmentGroup statuses for cancelled items
        for fg in order.fulfillment_groups:
            m_items = [i for i in order.items if i.merchant_id == fg.merchant_id]
            if not m_items:
                continue
            cancelled_count = sum(1 for i in m_items if i.item_status == "CANCELLED")
            if cancelled_count == len(m_items):
                fg.status = "CANCELLED"
            elif cancelled_count > 0:
                fg.status = "PARTIALLY_CANCELLED"

        if all_now_cancelled:
            order.status = "CANCELLED"
            order.cancelled_at = now
        if req.idempotency_key:
            order.cancel_idempotency_key = req.idempotency_key

        cancel_ref = f"CANC-{order.order_number}-{uuid.uuid4().hex[:6].upper()}"
        scope: str = "FULL" if all_now_cancelled else "PARTIAL"

        if all_now_cancelled:
            self._append_status_history(
                session,
                order=order,
                from_status=before_status,
                to_status="CANCELLED",
                changed_by_type=req.actor_type,
                changed_by_id=str(req.user_id),
                reason=req.reason,
                metadata={
                    "cancellation_reference": cancel_ref,
                    "scope": scope,
                    "refundable_amount": str(refundable_amount),
                },
            )
            session.add(
                OrderTrackingEvent(
                    order_id=order.id,
                    shipment_id=None,
                    event_type="CANCELLED",
                    event_source="CANCELLATION_ENGINE",
                    reference_id=cancel_ref,
                    description=f"Order cancelled ({scope}): {req.reason}",
                    simulated=False,
                    idempotency_key=f"cancel-event:{order.id}:{cancel_ref}",
                    metadata_json={
                        "refundable_amount": str(refundable_amount),
                        "inventory_released_units": released_units,
                    },
                    occurred_at=now,
                )
            )

        await self._write_audit(
            session,
            actor_type=req.actor_type,
            actor_id=str(req.user_id),
            action="ORDER_CANCELLED" if all_now_cancelled else "ORDER_ITEMS_CANCELLED",
            resource_type="ORDER",
            resource_id=str(order.id),
            before_state={"status": before_status},
            after_state={
                "status": order.status,
                "cancelled_item_ids": [str(i.id) for i in target_items],
                "refundable_amount": str(refundable_amount),
                "inventory_released_units": released_units,
                "payment_refunded": False,
            },
            metadata={"reason": req.reason, "cancellation_reference": cancel_ref},
        )

        await self._notifications.dispatch_event(
            session,
            user_id=order.user_id,
            notification_type="CANCELLATION_CONFIRMED",
            title=f"Cancellation Confirmed: {order.order_number}",
            body=(
                f"{'Full' if all_now_cancelled else 'Partial'} cancellation confirmed for "
                f"{order.order_number}. Eligible refundable amount: ₹{refundable_amount:.2f}. "
                f"Refund will be processed via the refund workflow."
            ),
            dedup_base_key=(
                f"CANCELLATION_CONFIRMED:{order.id}:"
                f"{cancel_ref if not all_now_cancelled else 'FULL'}"
            ),
            reference_type="ORDER",
            reference_id=str(order.id),
            metadata={
                "cancellation_reference": cancel_ref,
                "refundable_amount": str(refundable_amount),
            },
        )

        await session.commit()
        return CancelOrderResponse(
            order_id=order.id,
            order_number=order.order_number,
            order_status=order.status,
            cancellation_scope="FULL" if all_now_cancelled else "PARTIAL",
            cancelled_item_ids=[i.id for i in target_items],
            refundable_amount=refundable_amount,
            currency=order.currency,
            inventory_released_units=released_units,
            payment_refunded=False,
            refund_note=(
                "Cancellation confirmed and inventory released. Payment has NOT been marked "
                "refunded; submit a refund request via /api/v1/orders/{order_id}/refunds."
            ),
            cancellation_reference=cancel_ref,
            idempotency_replayed=False,
        )

    # ------------------------------------------------------------------
    # 3. Returns & Exchanges
    # ------------------------------------------------------------------

    async def _get_item_return_policy(
        self,
        session: AsyncSession,
        item: OrderItem,
    ) -> tuple[bool, int, str | None]:
        settings = get_settings()
        product = (
            await session.execute(select(Product).where(Product.id == item.product_id))
        ).scalar_one_or_none()
        merchant_setting = (
            await session.execute(
                select(MerchantSetting).where(MerchantSetting.merchant_id == item.merchant_id)
            )
        ).scalar_one_or_none()

        default_window = (
            merchant_setting.return_window_days
            if merchant_setting is not None
            else settings.default_return_window_days
        )

        if product is not None and isinstance(product.metadata_json, dict):
            if product.metadata_json.get("returnable") is False:
                return False, 0, "Product policy marks this item as non-returnable."
            override_days = product.metadata_json.get("return_window_days")
            if isinstance(override_days, int) and override_days >= 0:
                if override_days == 0:
                    return False, 0, "Product has a 0-day non-returnable policy."
                return True, override_days, None

        return True, default_window, None

    async def _returned_quantity_for_item(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        order_item_id: uuid.UUID,
    ) -> int:
        stmt = select(func.coalesce(func.sum(Return.quantity), 0)).where(
            Return.order_id == order_id,
            Return.order_item_id == order_item_id,
            Return.status.notin_(("REJECTED", "CANCELLED")),
        )
        return int((await session.execute(stmt)).scalar_one() or 0)

    def _to_return_read(self, ret: Return) -> ReturnRead:
        replacement_note: str | None = None
        if ret.return_type == "EXCHANGE":
            if ret.replacement_order_id is None:
                replacement_note = (
                    "Replacement variant stock verified; replacement order has NOT been created "
                    "yet pending return approval and receipt."
                )
            else:
                replacement_note = f"Replacement order {ret.replacement_order_id} created."
        return ReturnRead(
            id=ret.id,
            return_number=ret.return_number,
            order_id=ret.order_id,
            order_item_id=ret.order_item_id,
            user_id=ret.user_id,
            merchant_id=ret.merchant_id,
            return_type=ret.return_type,
            quantity=ret.quantity,
            reason_code=ret.reason_code,
            reason_details=ret.reason_details,
            status=ret.status,
            pickup_tracking_number=ret.pickup_tracking_number,
            replacement_variant_id=ret.replacement_variant_id,
            replacement_order_id=ret.replacement_order_id,
            replacement_note=replacement_note,
            refund_amount=ret.refund_amount,
            evidence_json=ret.evidence_json or {},
            approved_by=ret.approved_by,
            rejection_reason=ret.rejection_reason,
            simulated=True,
            requested_at=ret.requested_at,
            resolved_at=ret.resolved_at,
            created_at=ret.created_at,
            updated_at=ret.updated_at,
        )

    async def check_return_eligibility(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
    ) -> ReturnEligibilityResponse:
        order = await self._load_order(session, order_id, user_id=user_id)
        now = utc_now()
        delivered_at = order.delivered_at
        if delivered_at is None:
            delivered_shipments = [s.delivered_at for s in order.shipments if s.delivered_at]
            if delivered_shipments:
                delivered_at = max(delivered_shipments)

        items_out: list[ReturnEligibilityItem] = []
        any_eligible = False

        for item in order.items:
            returnable, window_days, policy_block_reason = await self._get_item_return_policy(
                session, item
            )
            already_returned = await self._returned_quantity_for_item(session, order.id, item.id)
            remaining_qty = max(item.quantity - already_returned, 0)
            expires_at = (
                delivered_at + timedelta(days=window_days)
                if delivered_at is not None and window_days > 0
                else None
            )

            if order.status not in {"DELIVERED", "RETURN_REQUESTED"}:
                eligible = False
                reason = (
                    f"Order must be DELIVERED before requesting a return (current: {order.status})."
                )
            elif item.item_status == "CANCELLED":
                eligible = False
                reason = "Cancelled items cannot be returned."
            elif not returnable:
                eligible = False
                reason = policy_block_reason or "Item is non-returnable."
            elif remaining_qty <= 0:
                eligible = False
                reason = "All purchased units of this item already have an active return request."
            elif delivered_at is None:
                eligible = False
                reason = "Delivery timestamp is unavailable; cannot verify return window."
            elif expires_at is not None and now > expires_at:
                eligible = False
                reason = (
                    f"Return window of {window_days} day(s) expired on "
                    f"{expires_at.strftime('%Y-%m-%d')}."
                )
            else:
                eligible = True
                reason = (
                    f"Eligible for return/exchange ({remaining_qty} unit(s) remaining) "
                    f"until {expires_at.strftime('%Y-%m-%d') if expires_at else 'policy end'}."
                )

            if eligible:
                any_eligible = True
            items_out.append(
                ReturnEligibilityItem(
                    order_item_id=item.id,
                    product_id=item.product_id,
                    product_name=item.product_name_snapshot,
                    sku=item.sku_snapshot,
                    quantity=remaining_qty,
                    unit_price=item.unit_price,
                    line_total=item.line_total,
                    eligible=eligible,
                    return_window_days=window_days,
                    window_expires_at=expires_at,
                    reason=reason,
                )
            )

        return ReturnEligibilityResponse(
            order_id=order.id,
            order_number=order.order_number,
            order_status=order.status,
            eligible=any_eligible,
            reason=(
                "One or more delivered items are eligible for return or exchange."
                if any_eligible
                else (items_out[0].reason if items_out else "Order is not eligible for return.")
            ),
            delivered_at=delivered_at,
            items=items_out,
        )

    async def create_return_request(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        req: CreateReturnRequest,
    ) -> ReturnRead:
        order = await self._load_order(session, order_id, user_id=req.user_id, for_update=True)

        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(Return).where(Return.idempotency_key == req.idempotency_key)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return self._to_return_read(existing)

        eligibility = await self.check_return_eligibility(session, order.id, user_id=req.user_id)
        if not eligibility.eligible:
            raise PostPurchaseError(
                eligibility.reason,
                status_code=409,
                error_code="RETURN_INELIGIBLE",
            )

        target_item: OrderItem | None = None
        if req.order_item_id is not None:
            for i in order.items:
                if i.id == req.order_item_id:
                    target_item = i
                    break
            if target_item is None:
                raise PostPurchaseError(
                    f"Order item {req.order_item_id} not found on order {order.order_number}.",
                    status_code=404,
                    error_code="ORDER_ITEM_NOT_FOUND",
                )
        else:
            # Default to first eligible item
            eligible_ids = {ei.order_item_id for ei in eligibility.items if ei.eligible}
            for i in order.items:
                if i.id in eligible_ids:
                    target_item = i
                    break

        if target_item is None:
            raise PostPurchaseError(
                "No eligible order item found for return.",
                status_code=409,
                error_code="RETURN_INELIGIBLE",
            )

        item_elig = next(ei for ei in eligibility.items if ei.order_item_id == target_item.id)
        if not item_elig.eligible:
            raise PostPurchaseError(
                item_elig.reason,
                status_code=409,
                error_code="RETURN_ITEM_INELIGIBLE",
            )

        qty = req.quantity or item_elig.quantity
        if qty > item_elig.quantity:
            raise PostPurchaseError(
                f"Requested return quantity ({qty}) exceeds remaining "
                f"returnable quantity ({item_elig.quantity}).",
                status_code=422,
                error_code="RETURN_QUANTITY_EXCEEDED",
            )

        replacement_variant_id: uuid.UUID | None = None
        if req.return_type == "EXCHANGE":
            if req.replacement_variant_id is None:
                raise PostPurchaseError(
                    "replacement_variant_id is required for an EXCHANGE request.",
                    status_code=422,
                    error_code="REPLACEMENT_VARIANT_REQUIRED",
                )
            variant = (
                await session.execute(
                    select(ProductVariant).where(
                        ProductVariant.id == req.replacement_variant_id,
                        ProductVariant.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if variant is None:
                raise PostPurchaseError(
                    "Selected replacement variant does not exist or is inactive.",
                    status_code=404,
                    error_code="REPLACEMENT_VARIANT_NOT_FOUND",
                )
            inv = (
                await session.execute(
                    select(Inventory)
                    .where(
                        Inventory.product_variant_id == variant.id,
                        (Inventory.stock_quantity - Inventory.reserved_quantity) >= qty,
                    )
                    .order_by((Inventory.stock_quantity - Inventory.reserved_quantity).desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if inv is None:
                raise PostPurchaseError(
                    f"Replacement variant SKU '{variant.sku}' has insufficient "
                    f"stock for exchange (needed {qty}).",
                    status_code=409,
                    error_code="REPLACEMENT_OUT_OF_STOCK",
                )
            replacement_variant_id = variant.id

        # Deterministic INR refund calculation for partial/full return
        unit_refundable = self._compute_item_refundable_amount(order, target_item) / Decimal(
            target_item.quantity
        )
        computed_refund = (
            _q(unit_refundable * Decimal(qty)) if req.return_type == "RETURN" else ZERO
        )

        return_number = f"RET-{utc_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        ret = Return(
            return_number=return_number,
            order_id=order.id,
            order_item_id=target_item.id,
            user_id=order.user_id,
            merchant_id=target_item.merchant_id,
            return_type=req.return_type,
            quantity=qty,
            reason_code=req.reason_code,
            reason_details=req.reason_details,
            status="REQUESTED",
            replacement_variant_id=replacement_variant_id,
            replacement_order_id=None,  # Never claim replacement order exists before creation
            refund_amount=computed_refund if req.return_type == "RETURN" else None,
            evidence_json={
                "image_refs": req.evidence_urls,
                "notes": req.evidence_notes,
            },
            idempotency_key=req.idempotency_key,
            requested_at=utc_now(),
        )
        session.add(ret)
        await session.flush()

        before_status = order.status
        if order.status == "DELIVERED":
            order.status = "RETURN_REQUESTED"
            target_item.item_status = "RETURN_REQUESTED"
            self._append_status_history(
                session,
                order=order,
                from_status=before_status,
                to_status="RETURN_REQUESTED",
                changed_by_type="USER",
                changed_by_id=str(req.user_id),
                reason=f"{req.return_type} requested ({req.reason_code}): {return_number}",
                metadata={"return_id": str(ret.id), "return_type": req.return_type},
            )

        session.add(
            OrderTrackingEvent(
                order_id=order.id,
                shipment_id=None,
                event_type="RETURN_REQUESTED",
                event_source="RETURNS_ENGINE",
                reference_id=return_number,
                description=(
                    f"{req.return_type} request {return_number} submitted for "
                    f"{qty}x {target_item.product_name_snapshot} ({req.reason_code})."
                ),
                simulated=False,
                idempotency_key=f"return-req:{ret.id}",
                metadata_json={
                    "return_id": str(ret.id),
                    "return_type": req.return_type,
                    "replacement_order_created": False,
                },
                occurred_at=utc_now(),
            )
        )

        await self._write_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action=f"{req.return_type}_REQUESTED",
            resource_type="RETURN",
            resource_id=str(ret.id),
            after_state={
                "return_number": return_number,
                "status": ret.status,
                "quantity": qty,
                "refund_amount": str(ret.refund_amount) if ret.refund_amount is not None else None,
                "replacement_variant_id": str(replacement_variant_id)
                if replacement_variant_id
                else None,
                "replacement_order_id": None,
            },
        )
        await session.commit()
        await session.refresh(ret)
        return self._to_return_read(ret)

    async def list_order_returns(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> ReturnListResponse:
        order = await self._load_order(session, order_id, user_id=user_id)
        rows = list(
            (
                await session.execute(
                    select(Return)
                    .where(Return.order_id == order.id)
                    .order_by(Return.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return ReturnListResponse(
            order_id=order.id, returns=[self._to_return_read(r) for r in rows]
        )

    async def get_return(
        self,
        session: AsyncSession,
        return_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> ReturnRead:
        ret = (
            await session.execute(select(Return).where(Return.id == return_id))
        ).scalar_one_or_none()
        if ret is None:
            raise PostPurchaseError(
                f"Return request {return_id} not found.",
                status_code=404,
                error_code="RETURN_NOT_FOUND",
            )
        if user_id is not None and ret.user_id != user_id:
            raise PostPurchaseError(
                "You are not authorized to access this return request.",
                status_code=403,
                error_code="RETURN_OWNERSHIP_DENIED",
            )
        return self._to_return_read(ret)

    async def approve_return(
        self,
        session: AsyncSession,
        return_id: uuid.UUID,
        req: ReturnDecisionRequest,
    ) -> ReturnRead:
        ret = (
            await session.execute(select(Return).where(Return.id == return_id).with_for_update())
        ).scalar_one_or_none()
        if ret is None:
            raise PostPurchaseError(
                "Return request not found.", status_code=404, error_code="RETURN_NOT_FOUND"
            )
        if ret.status != "REQUESTED":
            raise PostPurchaseError(
                f"Return {ret.return_number} cannot be approved from status '{ret.status}'.",
                status_code=409,
                error_code="INVALID_RETURN_TRANSITION",
            )

        order = await self._load_order(session, ret.order_id)
        pickup = self._pickup.schedule_pickup(
            return_number=ret.return_number,
            order_number=order.order_number,
        )
        ret.status = "PICKUP_SCHEDULED"
        ret.approved_by = req.reviewer_id
        ret.pickup_tracking_number = pickup.pickup_tracking_number

        session.add(
            OrderTrackingEvent(
                order_id=order.id,
                shipment_id=None,
                event_type="RETURN_PICKUP_SCHEDULED",
                event_source="LOCAL_REVERSE_PICKUP_SIMULATOR",
                reference_id=pickup.pickup_tracking_number,
                location="Customer Address (Simulated)",
                description=(
                    f"Return {ret.return_number} approved by {req.reviewer_id}; "
                    f"simulated reverse pickup scheduled ({pickup.scheduled_window})."
                ),
                simulated=True,
                idempotency_key=f"return-pickup-sched:{ret.id}",
                metadata_json={
                    "return_id": str(ret.id),
                    "carrier_name": pickup.carrier_name,
                    "disclaimer": pickup.disclaimer,
                },
                occurred_at=utc_now(),
            )
        )

        await self._write_audit(
            session,
            actor_type="ADMIN",
            actor_id=req.reviewer_id,
            action="RETURN_APPROVED",
            resource_type="RETURN",
            resource_id=str(ret.id),
            before_state={"status": "REQUESTED"},
            after_state={
                "status": ret.status,
                "pickup_tracking_number": ret.pickup_tracking_number,
            },
            metadata={"notes": req.notes, "simulated_pickup": True},
        )

        await self._notifications.dispatch_event(
            session,
            user_id=ret.user_id,
            notification_type="RETURN_APPROVED",
            title=f"Return Approved: {ret.return_number}",
            body=(
                f"Your {ret.return_type.lower()} request {ret.return_number} has been approved. "
                f"Simulated reverse pickup AWB: {pickup.pickup_tracking_number} "
                f"({pickup.scheduled_window})."
            ),
            dedup_base_key=f"RETURN_APPROVED:{ret.id}",
            reference_type="RETURN",
            reference_id=str(ret.id),
            metadata={"pickup_tracking_number": pickup.pickup_tracking_number, "simulated": True},
        )

        await session.commit()
        await session.refresh(ret)
        return self._to_return_read(ret)

    async def reject_return(
        self,
        session: AsyncSession,
        return_id: uuid.UUID,
        req: ReturnDecisionRequest,
    ) -> ReturnRead:
        ret = (
            await session.execute(select(Return).where(Return.id == return_id).with_for_update())
        ).scalar_one_or_none()
        if ret is None:
            raise PostPurchaseError(
                "Return request not found.", status_code=404, error_code="RETURN_NOT_FOUND"
            )
        if ret.status != "REQUESTED":
            raise PostPurchaseError(
                f"Return {ret.return_number} cannot be rejected from status '{ret.status}'.",
                status_code=409,
                error_code="INVALID_RETURN_TRANSITION",
            )

        ret.status = "REJECTED"
        ret.approved_by = req.reviewer_id
        ret.rejection_reason = req.notes or "Return request rejected after policy inspection."
        ret.resolved_at = utc_now()

        await self._write_audit(
            session,
            actor_type="ADMIN",
            actor_id=req.reviewer_id,
            action="RETURN_REJECTED",
            resource_type="RETURN",
            resource_id=str(ret.id),
            before_state={"status": "REQUESTED"},
            after_state={"status": "REJECTED", "rejection_reason": ret.rejection_reason},
        )
        await session.commit()
        await session.refresh(ret)
        return self._to_return_read(ret)

    async def ingest_return_pickup_event(
        self,
        session: AsyncSession,
        return_id: uuid.UUID,
        req: ReturnPickupEventRequest,
    ) -> ReturnRead:
        ret = (
            await session.execute(select(Return).where(Return.id == return_id).with_for_update())
        ).scalar_one_or_none()
        if ret is None:
            raise PostPurchaseError(
                "Return request not found.", status_code=404, error_code="RETURN_NOT_FOUND"
            )

        if req.idempotency_key:
            dup = (
                await session.execute(
                    select(OrderTrackingEvent).where(
                        OrderTrackingEvent.idempotency_key == req.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                return self._to_return_read(ret)

        valid_map = {
            "RETURN_PICKUP_SCHEDULED": ({"APPROVED", "REQUESTED"}, "PICKUP_SCHEDULED"),
            "RETURN_IN_TRANSIT": ({"PICKUP_SCHEDULED"}, "PICKED_UP"),
            "RETURN_RECEIVED": ({"PICKED_UP"}, "RECEIVED"),
        }
        allowed_from, next_status = valid_map[req.event_type]
        if ret.status not in allowed_from:
            raise PostPurchaseError(
                f"Cannot apply pickup event '{req.event_type}' when "
                f"return status is '{ret.status}'.",
                status_code=409,
                error_code="INVALID_RETURN_PICKUP_TRANSITION",
            )

        before_status = ret.status
        order = await self._load_order(session, ret.order_id, for_update=True)
        if req.event_type == "RETURN_PICKUP_SCHEDULED" and not ret.pickup_tracking_number:
            plan = self._pickup.schedule_pickup(
                return_number=ret.return_number,
                order_number=order.order_number,
            )
            ret.pickup_tracking_number = plan.pickup_tracking_number

        ret.status = next_status
        now = utc_now()
        if next_status == "RECEIVED":
            ret.resolved_at = now
            before_order_status = order.status
            if order.status in {"DELIVERED", "RETURN_REQUESTED"}:
                order.status = "RETURNED"
                self._append_status_history(
                    session,
                    order=order,
                    from_status=before_order_status,
                    to_status="RETURNED",
                    changed_by_type="SYSTEM",
                    changed_by_id="LOCAL_REVERSE_PICKUP_SIMULATOR",
                    reason=f"Return {ret.return_number} received at warehouse.",
                    metadata={"return_id": str(ret.id)},
                )
            for item in order.items:
                if ret.order_item_id is None or item.id == ret.order_item_id:
                    item.item_status = "RETURNED"

        session.add(
            OrderTrackingEvent(
                order_id=order.id,
                shipment_id=None,
                event_type=req.event_type,
                event_source="LOCAL_REVERSE_PICKUP_SIMULATOR",
                reference_id=req.reference_id or ret.pickup_tracking_number or ret.return_number,
                location=req.location or "Return Warehouse Hub (Simulated)",
                description=req.description or f"Simulated reverse pickup event {req.event_type}.",
                simulated=True,
                idempotency_key=req.idempotency_key,
                metadata_json={"return_id": str(ret.id), "simulated": True},
                occurred_at=now,
            )
        )

        await self._write_audit(
            session,
            actor_type="SYSTEM",
            actor_id="LOCAL_REVERSE_PICKUP_SIMULATOR",
            action=req.event_type,
            resource_type="RETURN",
            resource_id=str(ret.id),
            before_state={"status": before_status},
            after_state={"status": ret.status},
        )
        await session.commit()
        await session.refresh(ret)
        return self._to_return_read(ret)

    # ------------------------------------------------------------------
    # 4. Deterministic Refund Engine
    # ------------------------------------------------------------------

    def _to_refund_read(self, refund: Refund) -> RefundRead:
        return RefundRead(
            id=refund.id,
            payment_id=refund.payment_id,
            order_id=refund.order_id,
            refund_request_id=refund.refund_request_id,
            return_id=refund.return_id,
            cancellation_reference=refund.cancellation_reference,
            provider_refund_id=refund.provider_refund_id,
            idempotency_key=refund.idempotency_key,
            amount=refund.amount,
            currency=refund.currency,
            status=refund.status,
            reason=refund.reason,
            requires_human_approval=refund.requires_human_approval,
            approval_status=refund.approval_status,
            approved_by=refund.approved_by,
            approved_at=refund.approved_at,
            escalation_reason=refund.escalation_reason,
            processed_at=refund.processed_at,
            simulated=True,
            disclaimer=SIMULATED_REFUND_DISCLAIMER,
            created_at=refund.created_at,
            updated_at=refund.updated_at,
        )

    async def _count_recent_user_refunds(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
    ) -> int:
        cutoff = utc_now() - timedelta(days=30)
        stmt = (
            select(func.count(Refund.id))
            .join(Order, Refund.order_id == Order.id)
            .where(
                Order.user_id == user_id,
                Refund.created_at >= cutoff,
                Refund.status.notin_(("FAILED", "REJECTED")),
            )
        )
        return int((await session.execute(stmt)).scalar_one() or 0)

    async def _dispatch_refund_to_sandbox(
        self,
        session: AsyncSession,
        *,
        refund: Refund,
        payment: Payment,
        order: Order,
        refund_request: RefundRequest | None,
    ) -> None:
        dispatch = self._refund_gateway.initiate_refund(
            payment_reference=payment.provider_payment_id or str(payment.id),
            amount_inr=refund.amount,
            idempotency_key=refund.idempotency_key,
        )
        refund.provider_refund_id = dispatch.provider_refund_id
        refund.status = "PROCESSING"
        if refund_request is not None:
            refund_request.status = "PROCESSING"

        session.add(
            OrderTrackingEvent(
                order_id=order.id,
                shipment_id=None,
                event_type="REFUND_INITIATED",
                event_source="LOCAL_SANDBOX_REFUND_ADAPTER",
                reference_id=dispatch.provider_refund_id,
                description=(
                    f"Sandbox refund of ₹{refund.amount:.2f} initiated "
                    f"({dispatch.provider_refund_id})."
                ),
                simulated=True,
                idempotency_key=f"refund-init:{refund.id}",
                metadata_json={
                    "refund_id": str(refund.id),
                    "amount": str(refund.amount),
                    "disclaimer": dispatch.disclaimer,
                },
                occurred_at=utc_now(),
            )
        )
        await self._notifications.dispatch_event(
            session,
            user_id=order.user_id,
            notification_type="REFUND_INITIATED",
            title=f"Refund Initiated: {order.order_number}",
            body=(
                f"A sandbox refund of ₹{refund.amount:.2f} for order {order.order_number} "
                f"has been initiated (Ref: {dispatch.provider_refund_id})."
            ),
            dedup_base_key=f"REFUND_INITIATED:{refund.id}",
            reference_type="REFUND",
            reference_id=str(refund.id),
            metadata={
                "amount": str(refund.amount),
                "provider_refund_id": dispatch.provider_refund_id,
            },
        )

    async def create_refund(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        req: CreateRefundRequest,
    ) -> RefundRead:
        order = await self._load_order(session, order_id, user_id=req.user_id, for_update=True)
        idem_key = req.idempotency_key or f"rfnd-{order.id}-{uuid.uuid4().hex[:10]}"

        existing = (
            await session.execute(select(Refund).where(Refund.idempotency_key == idem_key))
        ).scalar_one_or_none()
        if existing is not None:
            return self._to_refund_read(existing)

        payment = (
            await session.execute(
                select(Payment)
                .where(
                    Payment.order_id == order.id,
                    Payment.status.in_(("CAPTURED", "PARTIALLY_REFUNDED")),
                )
                .order_by(Payment.created_at.desc())
                .with_for_update()
                .limit(1)
            )
        ).scalar_one_or_none()
        if payment is None:
            raise PostPurchaseError(
                f"Order {order.order_number} has no captured payment eligible for refund.",
                status_code=409,
                error_code="NO_CAPTURED_PAYMENT",
            )

        existing_refunded_stmt = select(func.coalesce(func.sum(Refund.amount), 0)).where(
            Refund.payment_id == payment.id,
            Refund.status.notin_(("FAILED", "REJECTED")),
        )
        already_refunded = _q(
            Decimal(str((await session.execute(existing_refunded_stmt)).scalar_one() or 0))
        )
        remaining_refundable = _q(payment.amount - already_refunded)

        linked_return: Return | None = None
        if req.return_id is not None:
            linked_return = (
                await session.execute(
                    select(Return).where(Return.id == req.return_id, Return.order_id == order.id)
                )
            ).scalar_one_or_none()
            if linked_return is None:
                raise PostPurchaseError(
                    f"Return {req.return_id} not found for order {order.order_number}.",
                    status_code=404,
                    error_code="RETURN_NOT_FOUND",
                )

        if req.amount is not None:
            refund_amount = _q(req.amount)
        elif linked_return is not None and linked_return.refund_amount is not None:
            refund_amount = _q(linked_return.refund_amount)
        else:
            refund_amount = remaining_refundable

        if refund_amount <= ZERO:
            raise PostPurchaseError(
                "No remaining refundable balance on captured payment.",
                status_code=409,
                error_code="ALREADY_FULLY_REFUNDED",
            )

        if already_refunded + refund_amount > payment.amount:
            raise PostPurchaseError(
                f"Requested refund ₹{refund_amount:.2f} plus existing "
                f"refunds ₹{already_refunded:.2f} "
                f"exceeds captured payment ₹{payment.amount:.2f}.",
                status_code=422,
                error_code="REFUND_EXCEEDS_CAPTURED_AMOUNT",
                details={
                    "captured_amount": str(payment.amount),
                    "already_refunded": str(already_refunded),
                    "requested_amount": str(refund_amount),
                    "max_remaining": str(remaining_refundable),
                },
            )

        settings = get_settings()
        auto_limit = _q(Decimal(str(settings.refund_auto_approve_limit_inr)))
        recent_refund_count = await self._count_recent_user_refunds(session, order.user_id)

        requires_human = False
        approval_status = "AUTO_APPROVED"
        escalation_reasons: list[str] = []

        if refund_amount > auto_limit:
            requires_human = True
            approval_status = "PENDING_HUMAN_APPROVAL"
            escalation_reasons.append(
                f"Refund amount ₹{refund_amount:.2f} exceeds auto-approval "
                f"limit of ₹{auto_limit:.2f}."
            )
        if recent_refund_count >= settings.refund_abuse_max_count_30d:
            requires_human = True
            approval_status = "PENDING_HUMAN_APPROVAL"
            escalation_reasons.append(
                f"Repeat-refund review triggered ({recent_refund_count} refunds in last 30 days)."
            )

        escalation_reason = " ".join(escalation_reasons) if escalation_reasons else None

        refund_request = RefundRequest(
            order_id=order.id,
            return_id=linked_return.id if linked_return else None,
            user_id=order.user_id,
            amount=refund_amount,
            currency=payment.currency,
            reason=req.reason,
            status="PENDING" if requires_human else "APPROVED",
            approved_by=None if requires_human else "AUTO_POLICY_ENGINE",
        )
        session.add(refund_request)
        await session.flush()

        refund = Refund(
            payment_id=payment.id,
            order_id=order.id,
            refund_request_id=refund_request.id,
            return_id=linked_return.id if linked_return else None,
            cancellation_reference=req.cancellation_reference,
            idempotency_key=idem_key,
            amount=refund_amount,
            currency=payment.currency,
            status="REQUESTED" if requires_human else "APPROVED",
            reason=req.reason,
            requires_human_approval=requires_human,
            approval_status=approval_status,
            approved_by=None if requires_human else "AUTO_POLICY_ENGINE",
            approved_at=None if requires_human else utc_now(),
            escalation_reason=escalation_reason,
        )
        session.add(refund)
        await session.flush()

        if requires_human:
            session.add(
                SupportTicket(
                    ticket_number=f"RFND-ESC-{uuid.uuid4().hex[:8].upper()}",
                    user_id=order.user_id,
                    order_id=order.id,
                    category="REFUND_APPROVAL",
                    subject=(
                        f"Human approval required for refund ₹{refund_amount:.2f} "
                        f"({order.order_number})"
                    ),
                    description=escalation_reason or "Refund requires manual operations approval.",
                    priority="HIGH",
                    status="OPEN",
                )
            )
        else:
            await self._dispatch_refund_to_sandbox(
                session,
                refund=refund,
                payment=payment,
                order=order,
                refund_request=refund_request,
            )

        await self._write_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="REFUND_REQUESTED",
            resource_type="REFUND",
            resource_id=str(refund.id),
            after_state={
                "amount": str(refund.amount),
                "status": refund.status,
                "requires_human_approval": requires_human,
                "approval_status": approval_status,
            },
            metadata={"escalation_reason": escalation_reason},
        )
        await session.commit()
        await session.refresh(refund)

        if req.auto_dispatch_sandbox and not requires_human:
            event_type_map = {
                "PROCESSING": "refund.processing",
                "SUCCEEDED": "refund.succeeded",
                "FAILED": "refund.failed",
            }
            wh_req = RefundWebhookRequest(
                event_id=f"evt_rfnd_{refund.id.hex[:10]}_{req.simulate_outcome.lower()}",
                event_type=event_type_map[req.simulate_outcome],
                provider_refund_id=refund.provider_refund_id,
                failure_reason=(
                    "Simulated sandbox bank reversal failure"
                    if req.simulate_outcome == "FAILED"
                    else None
                ),
            )
            sig = self._refund_gateway.sign_webhook_payload(
                wh_req.model_dump(mode="json", exclude_none=True)
            )
            wh_res = await self.process_refund_webhook(
                session,
                refund.id,
                wh_req,
                signature=sig,
            )
            return wh_res.refund

        return self._to_refund_read(refund)

    async def get_refund(
        self,
        session: AsyncSession,
        refund_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> RefundRead:
        refund = (
            await session.execute(select(Refund).where(Refund.id == refund_id))
        ).scalar_one_or_none()
        if refund is None:
            raise PostPurchaseError(
                f"Refund {refund_id} not found.", status_code=404, error_code="REFUND_NOT_FOUND"
            )
        if user_id is not None:
            order = await self._load_order(session, refund.order_id, user_id=user_id)
            _ = order
        return self._to_refund_read(refund)

    async def list_order_refunds(
        self,
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> list[RefundRead]:
        order = await self._load_order(session, order_id, user_id=user_id)
        rows = list(
            (
                await session.execute(
                    select(Refund)
                    .where(Refund.order_id == order.id)
                    .order_by(Refund.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [self._to_refund_read(r) for r in rows]

    async def approve_refund(
        self,
        session: AsyncSession,
        refund_id: uuid.UUID,
        req: RefundApprovalRequest,
    ) -> RefundRead:
        refund = (
            await session.execute(select(Refund).where(Refund.id == refund_id).with_for_update())
        ).scalar_one_or_none()
        if refund is None:
            raise PostPurchaseError(
                f"Refund {refund_id} not found.", status_code=404, error_code="REFUND_NOT_FOUND"
            )
        if refund.approval_status != "PENDING_HUMAN_APPROVAL" or refund.status != "REQUESTED":
            raise PostPurchaseError(
                f"Refund {refund.id} is not awaiting human approval "
                f"(status={refund.status}, approval={refund.approval_status}).",
                status_code=409,
                error_code="REFUND_NOT_PENDING_APPROVAL",
            )

        order = await self._load_order(session, refund.order_id, for_update=True)
        payment = (
            await session.execute(
                select(Payment).where(Payment.id == refund.payment_id).with_for_update()
            )
        ).scalar_one()
        refund_request = (
            await session.execute(
                select(RefundRequest).where(RefundRequest.id == refund.refund_request_id)
            )
        ).scalar_one_or_none()

        now = utc_now()
        refund.approved_by = req.approver_id
        refund.approved_at = now

        if not req.approved:
            refund.approval_status = "REJECTED"
            refund.status = "REJECTED"
            if refund_request is not None:
                refund_request.status = "REJECTED"
                refund_request.approved_by = req.approver_id
            await self._write_audit(
                session,
                actor_type="ADMIN",
                actor_id=req.approver_id,
                action="REFUND_REJECTED",
                resource_type="REFUND",
                resource_id=str(refund.id),
                before_state={"status": "REQUESTED"},
                after_state={"status": "REJECTED"},
                metadata={"notes": req.notes},
            )
            await session.commit()
            await session.refresh(refund)
            return self._to_refund_read(refund)

        refund.approval_status = "APPROVED"
        refund.status = "APPROVED"
        if refund_request is not None:
            refund_request.approved_by = req.approver_id
            refund_request.status = "APPROVED"

        await self._dispatch_refund_to_sandbox(
            session,
            refund=refund,
            payment=payment,
            order=order,
            refund_request=refund_request,
        )
        await self._write_audit(
            session,
            actor_type="ADMIN",
            actor_id=req.approver_id,
            action="REFUND_HUMAN_APPROVED",
            resource_type="REFUND",
            resource_id=str(refund.id),
            before_state={"status": "REQUESTED", "approval_status": "PENDING_HUMAN_APPROVAL"},
            after_state={"status": refund.status, "approval_status": refund.approval_status},
            metadata={"notes": req.notes},
        )
        await session.commit()
        await session.refresh(refund)

        if req.auto_dispatch_sandbox:
            event_type_map = {
                "PROCESSING": "refund.processing",
                "SUCCEEDED": "refund.succeeded",
                "FAILED": "refund.failed",
            }
            wh_req = RefundWebhookRequest(
                event_id=f"evt_rfnd_{refund.id.hex[:10]}_{req.simulate_outcome.lower()}",
                event_type=event_type_map[req.simulate_outcome],
                provider_refund_id=refund.provider_refund_id,
                failure_reason=(
                    "Simulated sandbox bank reversal failure"
                    if req.simulate_outcome == "FAILED"
                    else None
                ),
            )
            sig = self._refund_gateway.sign_webhook_payload(
                wh_req.model_dump(mode="json", exclude_none=True)
            )
            wh_res = await self.process_refund_webhook(
                session,
                refund.id,
                wh_req,
                signature=sig,
            )
            return wh_res.refund

        return self._to_refund_read(refund)

    async def process_refund_webhook(
        self,
        session: AsyncSession,
        refund_id: uuid.UUID,
        req: RefundWebhookRequest,
        *,
        signature: str,
    ) -> RefundWebhookResponse:
        payload_dict = req.model_dump(mode="json", exclude_none=False)
        # Support signing either with or without None fields
        payload_compact = {k: v for k, v in payload_dict.items() if v is not None}
        sig_valid = self._refund_gateway.verify_webhook_signature(payload_dict, signature) or (
            self._refund_gateway.verify_webhook_signature(payload_compact, signature)
        )
        if not sig_valid:
            raise PostPurchaseError(
                "Invalid refund webhook HMAC signature.",
                status_code=401,
                error_code="INVALID_WEBHOOK_SIGNATURE",
            )

        refund = (
            await session.execute(select(Refund).where(Refund.id == refund_id).with_for_update())
        ).scalar_one_or_none()
        if refund is None:
            raise PostPurchaseError(
                f"Refund {refund_id} not found.", status_code=404, error_code="REFUND_NOT_FOUND"
            )

        if refund.requires_human_approval and refund.approval_status != "APPROVED":
            raise PostPurchaseError(
                "Cannot settle a refund that has not received required human approval.",
                status_code=409,
                error_code="REFUND_AWAITING_APPROVAL",
            )

        existing_wh = (
            await session.execute(
                select(PaymentWebhook).where(PaymentWebhook.event_id == req.event_id)
            )
        ).scalar_one_or_none()
        if existing_wh is not None:
            return RefundWebhookResponse(
                refund=self._to_refund_read(refund),
                event_id=req.event_id,
                signature_verified=True,
                replayed=True,
            )

        order = await self._load_order(session, refund.order_id, for_update=True)
        payment = (
            await session.execute(
                select(Payment).where(Payment.id == refund.payment_id).with_for_update()
            )
        ).scalar_one()
        refund_request = (
            await session.execute(
                select(RefundRequest).where(RefundRequest.id == refund.refund_request_id)
            )
        ).scalar_one_or_none()

        now = req.occurred_at or utc_now()
        before_status = refund.status

        webhook_record = PaymentWebhook(
            provider="DEMO",
            event_id=req.event_id,
            event_type=req.event_type,
            payment_id=payment.id,
            processing_status="PROCESSED",
            signature_verified=True,
            payload=payload_dict,
            processed_at=now,
        )
        session.add(webhook_record)

        if req.event_type == "refund.processing":
            refund.status = "PROCESSING"
        elif req.event_type == "refund.succeeded":
            refund.status = "SUCCEEDED"
            refund.processed_at = now
            if req.provider_refund_id:
                refund.provider_refund_id = req.provider_refund_id

            session.add(
                PaymentTransaction(
                    payment_id=payment.id,
                    transaction_type="REFUND",
                    transaction_reference=f"RFND-TXN-{req.event_id[-12:]}-{uuid.uuid4().hex[:6]}",
                    provider_transaction_id=refund.provider_refund_id,
                    idempotency_key=f"wh-rfnd-txn:{req.event_id}",
                    amount=refund.amount,
                    currency=refund.currency,
                    status="SUCCESS",
                    redacted_response_json={"event_id": req.event_id, "simulated": True},
                )
            )
            if refund_request is not None:
                refund_request.status = "COMPLETED"
                refund_request.processed_at = now

            if refund.return_id is not None:
                ret = (
                    await session.execute(select(Return).where(Return.id == refund.return_id))
                ).scalar_one_or_none()
                if ret is not None:
                    ret.status = "COMPLETED"
                    ret.resolved_at = now

            # Recompute total succeeded refunds on payment deterministically
            succeeded_sum_stmt = select(func.coalesce(func.sum(Refund.amount), 0)).where(
                Refund.payment_id == payment.id,
                Refund.status == "SUCCEEDED",
            )
            await session.flush()
            total_succeeded = _q(
                Decimal(str((await session.execute(succeeded_sum_stmt)).scalar_one() or 0))
            )

            if total_succeeded >= payment.amount:
                payment.status = "REFUNDED"
                before_order_status = order.status
                order.status = "REFUNDED"
                self._append_status_history(
                    session,
                    order=order,
                    from_status=before_order_status,
                    to_status="REFUNDED",
                    changed_by_type="SYSTEM",
                    changed_by_id="LOCAL_SANDBOX_REFUND_WEBHOOK",
                    reason=f"Full refund settled via webhook {req.event_id}.",
                    metadata={"refund_id": str(refund.id), "amount": str(refund.amount)},
                )
            else:
                payment.status = "PARTIALLY_REFUNDED"

            session.add(
                OrderTrackingEvent(
                    order_id=order.id,
                    shipment_id=None,
                    event_type="REFUNDED",
                    event_source="LOCAL_SANDBOX_REFUND_WEBHOOK",
                    reference_id=refund.provider_refund_id or req.event_id,
                    description=f"Sandbox refund of ₹{refund.amount:.2f} succeeded.",
                    simulated=True,
                    idempotency_key=f"refund-settled:{req.event_id}",
                    metadata_json={
                        "refund_id": str(refund.id),
                        "amount": str(refund.amount),
                        "payment_status": payment.status,
                    },
                    occurred_at=now,
                )
            )

            await self._notifications.dispatch_event(
                session,
                user_id=order.user_id,
                notification_type="REFUND_SUCCEEDED",
                title=f"Refund Completed: {order.order_number}",
                body=(
                    f"Your sandbox refund of ₹{refund.amount:.2f} for order {order.order_number} "
                    f"has succeeded (Ref: {refund.provider_refund_id})."
                ),
                dedup_base_key=f"REFUND_SUCCEEDED:{refund.id}",
                reference_type="REFUND",
                reference_id=str(refund.id),
                metadata={"amount": str(refund.amount), "event_id": req.event_id},
            )
        elif req.event_type == "refund.failed":
            refund.status = "FAILED"
            refund.processed_at = now
            if refund_request is not None:
                refund_request.status = "FAILED"
                refund_request.processed_at = now
            session.add(
                PaymentTransaction(
                    payment_id=payment.id,
                    transaction_type="REFUND",
                    transaction_reference=f"RFND-FAIL-{req.event_id[-12:]}-{uuid.uuid4().hex[:6]}",
                    provider_transaction_id=refund.provider_refund_id,
                    idempotency_key=f"wh-rfnd-txn:{req.event_id}",
                    amount=refund.amount,
                    currency=refund.currency,
                    status="FAILED",
                    error_message=req.failure_reason or "Simulated refund gateway failure",
                    redacted_response_json={"event_id": req.event_id, "simulated": True},
                )
            )

        await self._write_audit(
            session,
            actor_type="SYSTEM",
            actor_id="LOCAL_SANDBOX_REFUND_WEBHOOK",
            action=f"WEBHOOK_{req.event_type.upper()}",
            resource_type="REFUND",
            resource_id=str(refund.id),
            before_state={"status": before_status},
            after_state={"status": refund.status, "payment_status": payment.status},
            metadata={"event_id": req.event_id},
        )
        await session.commit()
        await session.refresh(refund)
        return RefundWebhookResponse(
            refund=self._to_refund_read(refund),
            event_id=req.event_id,
            signature_verified=True,
            replayed=False,
        )

    # ------------------------------------------------------------------
    # 5. ONDC IGM-Compatible Grievance Workflow
    # ------------------------------------------------------------------

    def _to_grievance_read(self, case: GrievanceCase) -> GrievanceRead:
        events = sorted(case.events, key=lambda e: e.created_at)
        return GrievanceRead(
            id=case.id,
            issue_number=case.issue_number,
            external_igm_id=case.external_igm_id,
            user_id=case.user_id,
            order_id=case.order_id,
            shipment_id=case.shipment_id,
            merchant_id=case.merchant_id,
            support_ticket_id=case.support_ticket_id,
            category=case.category,
            status=case.status,
            description=case.description,
            evidence_json=case.evidence_json or {},
            seller_reference=case.seller_reference,
            simulated=case.simulated,
            disclaimer=SIMULATED_IGM_DISCLAIMER,
            response_due_at=case.response_due_at,
            resolution_due_at=case.resolution_due_at,
            escalated_at=case.escalated_at,
            resolved_at=case.resolved_at,
            resolution_summary=case.resolution_summary,
            events=[GrievanceEventRead.model_validate(e) for e in events],
            created_at=case.created_at,
            updated_at=case.updated_at,
        )

    async def create_grievance(
        self,
        session: AsyncSession,
        req: CreateGrievanceRequest,
    ) -> GrievanceRead:
        order = await self._load_order(session, req.order_id, user_id=req.user_id)

        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(GrievanceCase)
                    .where(GrievanceCase.idempotency_key == req.idempotency_key)
                    .options(selectinload(GrievanceCase.events))
                )
            ).scalar_one_or_none()
            if existing is not None:
                return self._to_grievance_read(existing)

        merchant_id = req.merchant_id
        if req.shipment_id is not None:
            matched = next((s for s in order.shipments if s.id == req.shipment_id), None)
            if matched is None:
                raise PostPurchaseError(
                    "Provided shipment_id does not belong to this order.",
                    status_code=404,
                    error_code="SHIPMENT_NOT_FOUND",
                )
            merchant_id = merchant_id or matched.merchant_id
        if merchant_id is None and order.items:
            merchant_id = order.items[0].merchant_id

        merchant_name: str | None = None
        if merchant_id is not None:
            merchant_name = (
                await session.execute(select(Merchant.name).where(Merchant.id == merchant_id))
            ).scalar_one_or_none()

        now = utc_now()
        resp_hours, res_hours = IGM_SLA_WINDOWS_HOURS.get(req.category, (24, 96))
        response_due_at = now + timedelta(hours=resp_hours)
        resolution_due_at = now + timedelta(hours=res_hours)

        issue_number = f"IGM-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        dispatch = self._igm.submit_issue(
            issue_number=issue_number,
            order_number=order.order_number,
            category=req.category,
            description=req.description,
            merchant_name=merchant_name,
            response_due_at=response_due_at,
            resolution_due_at=resolution_due_at,
        )

        # Link with existing operations SupportTicket table
        ticket = SupportTicket(
            ticket_number=f"TKT-{issue_number}",
            user_id=order.user_id,
            order_id=order.id,
            merchant_id=merchant_id,
            category=req.category,
            subject=f"[{req.category}] Grievance {issue_number} for {order.order_number}",
            description=req.description,
            priority="HIGH"
            if req.category in {"DAMAGED_PRODUCT", "MISSING_ITEM", "REFUND_DELAY"}
            else "MEDIUM",
            status="OPEN",
        )
        session.add(ticket)
        await session.flush()

        case = GrievanceCase(
            issue_number=issue_number,
            external_igm_id=dispatch.external_igm_id,
            user_id=order.user_id,
            order_id=order.id,
            shipment_id=req.shipment_id,
            merchant_id=merchant_id,
            support_ticket_id=ticket.id,
            category=req.category,
            status="OPEN",
            description=req.description,
            evidence_json={"image_refs": req.evidence_urls, "notes": req.evidence_notes},
            seller_reference=dispatch.seller_reference,
            simulated=dispatch.simulated,
            response_due_at=response_due_at,
            resolution_due_at=resolution_due_at,
            idempotency_key=req.idempotency_key,
        )
        session.add(case)
        await session.flush()

        session.add(
            GrievanceEvent(
                grievance_id=case.id,
                direction="OUTBOUND",
                event_type="ISSUE_OPENED",
                from_status=None,
                to_status="OPEN",
                actor_type="USER",
                actor_id=str(req.user_id),
                summary=(
                    f"ONDC IGM-compatible issue {issue_number} opened (simulated local network)."
                ),
                payload_json=dispatch.beckn_issue_payload,
                simulated=True,
                idempotency_key=f"igm-open:{case.id}",
            )
        )

        await self._write_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="GRIEVANCE_OPENED",
            resource_type="GRIEVANCE",
            resource_id=str(case.id),
            after_state={
                "issue_number": issue_number,
                "category": req.category,
                "status": "OPEN",
                "external_igm_id": dispatch.external_igm_id,
                "simulated": True,
            },
        )

        await self._notifications.dispatch_event(
            session,
            user_id=order.user_id,
            notification_type="GRIEVANCE_STATUS_CHANGED",
            title=f"Grievance Opened: {issue_number}",
            body=(
                f"Issue {issue_number} ({req.category}) opened for order {order.order_number}. "
                f"Response due by {response_due_at.strftime('%Y-%m-%d %H:%M UTC')} (simulated IGM)."
            ),
            dedup_base_key=f"GRIEVANCE_STATUS:{case.id}:OPEN",
            reference_type="GRIEVANCE",
            reference_id=str(case.id),
            metadata={"issue_number": issue_number, "status": "OPEN", "simulated": True},
        )
        await session.commit()
        return await self.get_grievance(session, case.id)

    async def get_grievance(
        self,
        session: AsyncSession,
        issue_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> GrievanceRead:
        case = (
            await session.execute(
                select(GrievanceCase)
                .where(GrievanceCase.id == issue_id)
                .options(selectinload(GrievanceCase.events))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if case is None:
            raise PostPurchaseError(
                f"Grievance issue {issue_id} not found.",
                status_code=404,
                error_code="GRIEVANCE_NOT_FOUND",
            )
        if user_id is not None and case.user_id != user_id:
            raise PostPurchaseError(
                "You are not authorized to access this grievance case.",
                status_code=403,
                error_code="GRIEVANCE_OWNERSHIP_DENIED",
            )
        return self._to_grievance_read(case)

    async def list_grievances(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID | None = None,
        order_id: uuid.UUID | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> GrievanceListResponse:
        stmt = (
            select(GrievanceCase)
            .options(selectinload(GrievanceCase.events))
            .order_by(GrievanceCase.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if user_id is not None:
            stmt = stmt.where(GrievanceCase.user_id == user_id)
        if order_id is not None:
            stmt = stmt.where(GrievanceCase.order_id == order_id)
        if status is not None:
            stmt = stmt.where(GrievanceCase.status == status)

        cases = list((await session.execute(stmt)).scalars().all())
        return GrievanceListResponse(
            total=len(cases),
            issues=[self._to_grievance_read(c) for c in cases],
        )

    async def record_grievance_event(
        self,
        session: AsyncSession,
        issue_id: uuid.UUID,
        req: GrievanceEventCreateRequest,
    ) -> GrievanceRead:
        case = (
            await session.execute(
                select(GrievanceCase)
                .where(GrievanceCase.id == issue_id)
                .options(selectinload(GrievanceCase.events))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if case is None:
            raise PostPurchaseError(
                "Grievance issue not found.", status_code=404, error_code="GRIEVANCE_NOT_FOUND"
            )

        if req.idempotency_key:
            dup = (
                await session.execute(
                    select(GrievanceEvent).where(
                        GrievanceEvent.idempotency_key == req.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                return self._to_grievance_read(case)

        from_status = case.status
        to_status = req.to_status or case.status
        if to_status != from_status:
            allowed = ALLOWED_GRIEVANCE_TRANSITIONS.get(from_status, set())
            if to_status not in allowed:
                raise PostPurchaseError(
                    f"Invalid grievance transition from '{from_status}' to '{to_status}'.",
                    status_code=409,
                    error_code="INVALID_GRIEVANCE_TRANSITION",
                )
            case.status = to_status
            if to_status in {"RESOLVED", "CLOSED"}:
                case.resolved_at = utc_now()
            if case.support_ticket_id is not None:
                ticket = (
                    await session.execute(
                        select(SupportTicket).where(SupportTicket.id == case.support_ticket_id)
                    )
                ).scalar_one_or_none()
                if ticket is not None:
                    ticket.status = {
                        "ACKNOWLEDGED": "IN_PROGRESS",
                        "IN_PROGRESS": "IN_PROGRESS",
                        "ESCALATED": "IN_PROGRESS",
                        "RESOLVED": "RESOLVED",
                        "CLOSED": "CLOSED",
                    }.get(to_status, ticket.status)

        session.add(
            GrievanceEvent(
                grievance_id=case.id,
                direction=req.direction,
                event_type=req.event_type,
                from_status=from_status,
                to_status=to_status,
                actor_type=req.actor_type,
                actor_id=req.actor_id,
                summary=req.summary,
                payload_json=req.payload,
                simulated=True,
                idempotency_key=req.idempotency_key,
            )
        )

        if to_status != from_status:
            await self._notifications.dispatch_event(
                session,
                user_id=case.user_id,
                notification_type="GRIEVANCE_STATUS_CHANGED",
                title=f"Grievance {case.issue_number} Updated: {to_status}",
                body=(
                    f"Issue {case.issue_number} moved from {from_status} "
                    f"to {to_status}: {req.summary}"
                ),
                dedup_base_key=f"GRIEVANCE_STATUS:{case.id}:{to_status}:{req.event_type}",
                reference_type="GRIEVANCE",
                reference_id=str(case.id),
                metadata={"from_status": from_status, "to_status": to_status},
            )

        await session.commit()
        return await self.get_grievance(session, case.id)

    async def escalate_grievance(
        self,
        session: AsyncSession,
        issue_id: uuid.UUID,
        req: GrievanceEscalateRequest,
    ) -> GrievanceRead:
        case = (
            await session.execute(
                select(GrievanceCase)
                .where(GrievanceCase.id == issue_id)
                .options(selectinload(GrievanceCase.events))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if case is None:
            raise PostPurchaseError(
                "Grievance issue not found.", status_code=404, error_code="GRIEVANCE_NOT_FOUND"
            )
        if req.user_id is not None and case.user_id != req.user_id:
            raise PostPurchaseError(
                "You are not authorized to escalate this grievance.",
                status_code=403,
                error_code="GRIEVANCE_OWNERSHIP_DENIED",
            )
        if case.status == "CLOSED":
            raise PostPurchaseError(
                "Closed grievances cannot be escalated.",
                status_code=409,
                error_code="GRIEVANCE_CLOSED",
            )

        from_status = case.status
        escalation_payload = self._igm.escalate_issue(
            issue_number=case.issue_number,
            external_igm_id=case.external_igm_id,
            reason=req.reason,
        )
        case.status = "ESCALATED"
        case.escalated_at = utc_now()

        if case.support_ticket_id is not None:
            ticket = (
                await session.execute(
                    select(SupportTicket).where(SupportTicket.id == case.support_ticket_id)
                )
            ).scalar_one_or_none()
            if ticket is not None:
                ticket.priority = "URGENT"
                ticket.status = "IN_PROGRESS"

        session.add(
            GrievanceEvent(
                grievance_id=case.id,
                direction="OUTBOUND",
                event_type="ISSUE_ESCALATED",
                from_status=from_status,
                to_status="ESCALATED",
                actor_type=req.actor_type,
                actor_id=str(req.user_id) if req.user_id else "SYSTEM",
                summary=f"Grievance escalated to GRO/ODR desk (simulated): {req.reason}",
                payload_json=escalation_payload,
                simulated=True,
            )
        )
        await self._write_audit(
            session,
            actor_type=req.actor_type,
            actor_id=str(req.user_id) if req.user_id else None,
            action="GRIEVANCE_ESCALATED",
            resource_type="GRIEVANCE",
            resource_id=str(case.id),
            before_state={"status": from_status},
            after_state={"status": "ESCALATED"},
            metadata={"reason": req.reason},
        )
        await self._notifications.dispatch_event(
            session,
            user_id=case.user_id,
            notification_type="GRIEVANCE_STATUS_CHANGED",
            title=f"Grievance Escalated: {case.issue_number}",
            body=(
                f"Your grievance {case.issue_number} has been escalated "
                f"to human/GRO review: {req.reason}"
            ),
            dedup_base_key=f"GRIEVANCE_STATUS:{case.id}:ESCALATED",
            reference_type="GRIEVANCE",
            reference_id=str(case.id),
            metadata={"status": "ESCALATED"},
        )
        await session.commit()
        return await self.get_grievance(session, case.id)

    async def resolve_grievance(
        self,
        session: AsyncSession,
        issue_id: uuid.UUID,
        req: GrievanceResolveRequest,
    ) -> GrievanceRead:
        case = (
            await session.execute(
                select(GrievanceCase)
                .where(GrievanceCase.id == issue_id)
                .options(selectinload(GrievanceCase.events))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if case is None:
            raise PostPurchaseError(
                "Grievance issue not found.", status_code=404, error_code="GRIEVANCE_NOT_FOUND"
            )
        if case.status == "CLOSED":
            raise PostPurchaseError(
                "Grievance is already closed.", status_code=409, error_code="GRIEVANCE_CLOSED"
            )

        from_status = case.status
        target_status = "CLOSED" if req.close_immediately else "RESOLVED"
        case.status = target_status
        case.resolved_at = utc_now()
        case.resolution_summary = req.resolution_summary

        if case.support_ticket_id is not None:
            ticket = (
                await session.execute(
                    select(SupportTicket).where(SupportTicket.id == case.support_ticket_id)
                )
            ).scalar_one_or_none()
            if ticket is not None:
                ticket.status = "CLOSED" if req.close_immediately else "RESOLVED"
                ticket.resolved_at = case.resolved_at

        session.add(
            GrievanceEvent(
                grievance_id=case.id,
                direction="INBOUND",
                event_type="ISSUE_RESOLVED",
                from_status=from_status,
                to_status=target_status,
                actor_type="ADMIN",
                actor_id=req.actor_id,
                summary=req.resolution_summary,
                payload_json={"resolution_summary": req.resolution_summary, "simulated": True},
                simulated=True,
            )
        )
        await self._write_audit(
            session,
            actor_type="ADMIN",
            actor_id=req.actor_id,
            action="GRIEVANCE_RESOLVED",
            resource_type="GRIEVANCE",
            resource_id=str(case.id),
            before_state={"status": from_status},
            after_state={"status": target_status, "resolution_summary": req.resolution_summary},
        )
        await self._notifications.dispatch_event(
            session,
            user_id=case.user_id,
            notification_type="GRIEVANCE_STATUS_CHANGED",
            title=f"Grievance Resolved: {case.issue_number}",
            body=f"Grievance {case.issue_number} is now {target_status}: {req.resolution_summary}",
            dedup_base_key=f"GRIEVANCE_STATUS:{case.id}:{target_status}",
            reference_type="GRIEVANCE",
            reference_id=str(case.id),
            metadata={"status": target_status},
        )
        await session.commit()
        return await self.get_grievance(session, case.id)

    # ------------------------------------------------------------------
    # 6. Human Support Escalation & Notifications
    # ------------------------------------------------------------------

    async def escalate_to_human_support(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        order_id: uuid.UUID | None,
        reason: str,
        category: str = "HUMAN_ESCALATION",
    ) -> dict[str, Any]:
        if order_id is not None:
            await self._load_order(session, order_id, user_id=user_id)

        ticket_number = f"SUP-{utc_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        ticket = SupportTicket(
            ticket_number=ticket_number,
            user_id=user_id,
            order_id=order_id,
            category=category,
            subject=f"Human Support Escalation: {ticket_number}",
            description=reason,
            priority="URGENT",
            status="OPEN",
            assigned_to="human-resolution-queue",
        )
        session.add(ticket)
        await session.flush()

        await self._write_audit(
            session,
            actor_type="AGENT",
            actor_id=str(user_id),
            action="ESCALATED_TO_HUMAN_SUPPORT",
            resource_type="SUPPORT_TICKET",
            resource_id=str(ticket.id),
            after_state={"ticket_number": ticket_number, "priority": "URGENT", "status": "OPEN"},
            metadata={"order_id": str(order_id) if order_id else None, "reason": reason},
        )
        await session.commit()
        return {
            "ticket_id": str(ticket.id),
            "ticket_number": ticket.ticket_number,
            "priority": ticket.priority,
            "status": ticket.status,
            "assigned_to": ticket.assigned_to,
            "reason": reason,
        }

    async def list_notifications(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        limit: int = 50,
    ) -> NotificationListResponse:
        rows = list(
            (
                await session.execute(
                    select(Notification)
                    .where(Notification.user_id == user_id)
                    .order_by(Notification.created_at.desc())
                    .limit(min(max(limit, 1), 100))
                )
            )
            .scalars()
            .all()
        )
        unread = sum(1 for n in rows if n.status != "READ")
        return NotificationListResponse(
            total=len(rows),
            unread_count=unread,
            notifications=[NotificationRead.model_validate(n) for n in rows],
        )

    async def mark_notification_read(
        self,
        session: AsyncSession,
        notification_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
    ) -> NotificationRead:
        notif = (
            await session.execute(select(Notification).where(Notification.id == notification_id))
        ).scalar_one_or_none()
        if notif is None:
            raise PostPurchaseError(
                "Notification not found.", status_code=404, error_code="NOTIFICATION_NOT_FOUND"
            )
        if notif.user_id != user_id:
            raise PostPurchaseError(
                "Unauthorized notification access.",
                status_code=403,
                error_code="NOTIFICATION_OWNERSHIP_DENIED",
            )
        notif.status = "READ"
        notif.read_at = utc_now()
        await session.commit()
        await session.refresh(notif)
        return NotificationRead.model_validate(notif)
