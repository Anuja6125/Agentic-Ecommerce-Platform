from __future__ import annotations

import hmac
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user, resolve_scoped_user_id
from app.core.config import get_settings
from app.db.session import DbSession
from app.domains.checkout.schemas import MerchantFulfillmentGroupRead
from app.domains.post_purchase.schemas import (
    CancellationEligibilityResponse,
    CancelOrderRequest,
    CancelOrderResponse,
    CreateGrievanceRequest,
    CreateRefundRequest,
    CreateReturnRequest,
    GrievanceEscalateRequest,
    GrievanceEventCreateRequest,
    GrievanceListResponse,
    GrievanceRead,
    GrievanceResolveRequest,
    NotificationListResponse,
    NotificationRead,
    OrderListResponse,
    OrderTrackingResponse,
    RefundApprovalRequest,
    RefundRead,
    RefundWebhookRequest,
    RefundWebhookResponse,
    ReturnDecisionRequest,
    ReturnEligibilityResponse,
    ReturnListResponse,
    ReturnPickupEventRequest,
    ReturnRead,
    TrackingEventIngestRequest,
)
from app.modules.post_purchase.service import PostPurchaseError, PostPurchaseService

router = APIRouter(tags=["6. Commerce Execution & MCP Hub"])
refunds_router = APIRouter(tags=["8. Payment & Settlement Engine"])


def _get_service(request: Request) -> PostPurchaseService:
    svc = getattr(request.app.state, "post_purchase_service", None)
    if svc is None:
        svc = PostPurchaseService()
        request.app.state.post_purchase_service = svc
    return svc


def _verify_internal_key(x_internal_api_key: str | None) -> None:
    expected = get_settings().internal_tracking_api_key
    if not x_internal_api_key or not hmac.compare_digest(x_internal_api_key, expected):
        raise PostPurchaseError(
            "Valid X-Internal-API-Key header is required for internal/demo tracking events.",
            status_code=401,
            error_code="INTERNAL_API_KEY_INVALID",
        )


# ----------------------------------------------------------------------
# Order Listing, Tracking & Cancellation
# ----------------------------------------------------------------------


@router.get(
    "/orders",
    response_model=OrderListResponse,
    summary="List orders for a user with item and shipment counts",
)
async def list_orders(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> OrderListResponse:
    assert_actor_owns_user(auth, user_id)
    svc = _get_service(request)
    return await svc.list_orders(session, user_id=user_id, status=status_filter, limit=limit)


@router.get(
    "/orders/{order_id}/fulfillment-groups",
    response_model=list[MerchantFulfillmentGroupRead],
    summary="List merchant-specific child fulfillment groups split from a parent universal order",
)
async def list_order_fulfillment_groups(
    order_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[MerchantFulfillmentGroupRead]:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.get_order_fulfillment_groups(session, order_id, user_id=effective_uid)


@router.get(
    "/orders/{order_id}/tracking",
    response_model=OrderTrackingResponse,
    summary="Retrieve multi-merchant shipment tracking and append-only timeline for an order",
)
async def get_order_tracking(
    order_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> OrderTrackingResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.get_order_tracking(session, order_id, user_id=effective_uid)


@router.post(
    "/orders/{order_id}/tracking/events",
    response_model=OrderTrackingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a simulated or internal shipment tracking event (protected)",
)
async def ingest_tracking_event(
    order_id: uuid.UUID,
    payload: TrackingEventIngestRequest,
    session: DbSession,
    request: Request,
    x_internal_api_key: Annotated[str | None, Header(alias="X-Internal-API-Key")] = None,
) -> OrderTrackingResponse:
    _verify_internal_key(x_internal_api_key)
    svc = _get_service(request)
    return await svc.ingest_tracking_event(session, order_id, payload)


@router.get(
    "/orders/{order_id}/cancel-eligibility",
    response_model=CancellationEligibilityResponse,
    summary="Check deterministic full and item-level cancellation eligibility for an order",
)
async def check_cancel_eligibility(
    order_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> CancellationEligibilityResponse:
    assert_actor_owns_user(auth, user_id)
    svc = _get_service(request)
    return await svc.check_cancellation_eligibility(session, order_id, user_id=user_id)


@router.post(
    "/orders/{order_id}/cancel",
    response_model=CancelOrderResponse,
    summary="Cancel an order or selected order items deterministically with stock release",
)
async def cancel_order(
    order_id: uuid.UUID,
    payload: CancelOrderRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> CancelOrderResponse:
    assert_actor_owns_user(auth, payload.user_id)
    svc = _get_service(request)
    return await svc.cancel_order(session, order_id, payload)


# ----------------------------------------------------------------------
# Returns & Exchanges
# ----------------------------------------------------------------------


@router.get(
    "/orders/{order_id}/return-eligibility",
    response_model=ReturnEligibilityResponse,
    summary="Check deterministic return and exchange eligibility for an order",
)
async def check_return_eligibility(
    order_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> ReturnEligibilityResponse:
    assert_actor_owns_user(auth, user_id)
    svc = _get_service(request)
    return await svc.check_return_eligibility(session, order_id, user_id=user_id)


@router.post(
    "/orders/{order_id}/returns",
    response_model=ReturnRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a return or exchange request for a delivered order",
)
async def create_return(
    order_id: uuid.UUID,
    payload: CreateReturnRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> ReturnRead:
    assert_actor_owns_user(auth, payload.user_id)
    svc = _get_service(request)
    return await svc.create_return_request(session, order_id, payload)


@router.get(
    "/orders/{order_id}/returns",
    response_model=ReturnListResponse,
    summary="List return and exchange requests for an order",
)
async def list_order_returns(
    order_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> ReturnListResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.list_order_returns(session, order_id, user_id=effective_uid)


@router.get(
    "/returns/{return_id}",
    response_model=ReturnRead,
    summary="Retrieve a single return or exchange request by ID",
)
async def get_return(
    return_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> ReturnRead:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.get_return(session, return_id, user_id=effective_uid)


@router.post(
    "/returns/{return_id}/pickup/events",
    response_model=ReturnRead,
    summary="Ingest a simulated reverse-pickup lifecycle event (protected)",
)
async def ingest_return_pickup_event(
    return_id: uuid.UUID,
    payload: ReturnPickupEventRequest,
    session: DbSession,
    request: Request,
    x_internal_api_key: Annotated[str | None, Header(alias="X-Internal-API-Key")] = None,
) -> ReturnRead:
    _verify_internal_key(x_internal_api_key)
    svc = _get_service(request)
    return await svc.ingest_return_pickup_event(session, return_id, payload)


@router.post(
    "/returns/{return_id}/approve",
    response_model=ReturnRead,
    summary="Approve a return request and schedule simulated reverse pickup",
)
async def approve_return(
    return_id: uuid.UUID,
    payload: ReturnDecisionRequest,
    session: DbSession,
    request: Request,
) -> ReturnRead:
    svc = _get_service(request)
    return await svc.approve_return(session, return_id, payload)


@router.post(
    "/returns/{return_id}/reject",
    response_model=ReturnRead,
    summary="Reject a return request with reason",
)
async def reject_return(
    return_id: uuid.UUID,
    payload: ReturnDecisionRequest,
    session: DbSession,
    request: Request,
) -> ReturnRead:
    svc = _get_service(request)
    return await svc.reject_return(session, return_id, payload)


# ----------------------------------------------------------------------
# Deterministic Refund Engine (Payment & Settlement Tag)
# ----------------------------------------------------------------------


@refunds_router.post(
    "/orders/{order_id}/refunds",
    response_model=RefundRead,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate a deterministic refund with INR ceiling and approval guardrails",
)
async def create_refund(
    order_id: uuid.UUID,
    payload: CreateRefundRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> RefundRead:
    assert_actor_owns_user(auth, payload.user_id)
    svc = _get_service(request)
    return await svc.create_refund(session, order_id, payload)


@refunds_router.get(
    "/orders/{order_id}/refunds",
    response_model=list[RefundRead],
    summary="List all refunds linked to an order",
)
async def list_order_refunds(
    order_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[RefundRead]:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.list_order_refunds(session, order_id, user_id=effective_uid)


@refunds_router.get(
    "/refunds/{refund_id}",
    response_model=RefundRead,
    summary="Retrieve refund status and approval details",
)
async def get_refund(
    refund_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> RefundRead:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.get_refund(session, refund_id, user_id=effective_uid)


@refunds_router.post(
    "/refunds/{refund_id}/approve",
    response_model=RefundRead,
    summary="Approve or reject a high-value or flagged refund requiring human review",
)
async def approve_refund(
    refund_id: uuid.UUID,
    payload: RefundApprovalRequest,
    session: DbSession,
    request: Request,
) -> RefundRead:
    svc = _get_service(request)
    return await svc.approve_refund(session, refund_id, payload)


@refunds_router.post(
    "/refunds/{refund_id}/webhooks",
    response_model=RefundWebhookResponse,
    summary="Process an HMAC-signed, replay-safe sandbox refund settlement webhook",
)
async def process_refund_webhook(
    refund_id: uuid.UUID,
    payload: RefundWebhookRequest,
    session: DbSession,
    request: Request,
    x_refund_webhook_signature: Annotated[
        str | None, Header(alias="X-Refund-Webhook-Signature")
    ] = None,
) -> RefundWebhookResponse:
    if not x_refund_webhook_signature:
        raise PostPurchaseError(
            "X-Refund-Webhook-Signature header is required.",
            status_code=401,
            error_code="MISSING_WEBHOOK_SIGNATURE",
        )
    svc = _get_service(request)
    return await svc.process_refund_webhook(
        session,
        refund_id,
        payload,
        signature=x_refund_webhook_signature,
    )


# ----------------------------------------------------------------------
# ONDC IGM-Compatible Grievance Workflow
# ----------------------------------------------------------------------


@router.post(
    "/igm/issues",
    response_model=GrievanceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an ONDC IGM-compatible grievance issue (local simulator)",
)
async def create_igm_issue(
    payload: CreateGrievanceRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> GrievanceRead:
    assert_actor_owns_user(auth, payload.user_id)
    svc = _get_service(request)
    return await svc.create_grievance(session, payload)


@router.get(
    "/igm/issues",
    response_model=GrievanceListResponse,
    summary="List ONDC IGM-compatible grievance issues",
)
async def list_igm_issues(
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
    order_id: Annotated[uuid.UUID | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> GrievanceListResponse:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.list_grievances(
        session,
        user_id=effective_uid,
        order_id=order_id,
        status=status_filter,
        limit=limit,
    )


@router.get(
    "/igm/issues/{issue_id}",
    response_model=GrievanceRead,
    summary="Retrieve an ONDC IGM-compatible grievance issue with timeline events",
)
async def get_igm_issue(
    issue_id: uuid.UUID,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> GrievanceRead:
    effective_uid = resolve_scoped_user_id(auth, user_id)
    svc = _get_service(request)
    return await svc.get_grievance(session, issue_id, user_id=effective_uid)


@router.post(
    "/igm/issues/{issue_id}/events",
    response_model=GrievanceRead,
    summary="Record an inbound or outbound IGM grievance event",
)
async def record_igm_event(
    issue_id: uuid.UUID,
    payload: GrievanceEventCreateRequest,
    session: DbSession,
    request: Request,
) -> GrievanceRead:
    svc = _get_service(request)
    return await svc.record_grievance_event(session, issue_id, payload)


@router.post(
    "/igm/issues/{issue_id}/escalate",
    response_model=GrievanceRead,
    summary="Escalate an ONDC IGM-compatible grievance to GRO/ODR human review",
)
async def escalate_igm_issue(
    issue_id: uuid.UUID,
    payload: GrievanceEscalateRequest,
    session: DbSession,
    request: Request,
) -> GrievanceRead:
    svc = _get_service(request)
    return await svc.escalate_grievance(session, issue_id, payload)


@router.post(
    "/igm/issues/{issue_id}/resolve",
    response_model=GrievanceRead,
    summary="Resolve or close an ONDC IGM-compatible grievance issue",
)
async def resolve_igm_issue(
    issue_id: uuid.UUID,
    payload: GrievanceResolveRequest,
    session: DbSession,
    request: Request,
) -> GrievanceRead:
    svc = _get_service(request)
    return await svc.resolve_grievance(session, issue_id, payload)


# ----------------------------------------------------------------------
# Proactive Notifications
# ----------------------------------------------------------------------


@router.get(
    "/notifications",
    response_model=NotificationListResponse,
    summary="List proactive post-purchase notifications for a shopper",
)
async def list_notifications(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> NotificationListResponse:
    assert_actor_owns_user(auth, user_id)
    svc = _get_service(request)
    return await svc.list_notifications(session, user_id=user_id, limit=limit)


@router.patch(
    "/notifications/{notification_id}/read",
    response_model=NotificationRead,
    summary="Mark a proactive notification as read",
)
async def mark_notification_read(
    notification_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> NotificationRead:
    assert_actor_owns_user(auth, user_id)
    svc = _get_service(request)
    return await svc.mark_notification_read(session, notification_id, user_id=user_id)
