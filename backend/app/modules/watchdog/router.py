from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user
from app.db.session import DbSession
from app.domains.post_purchase.schemas import NotificationRead
from app.modules.watchdog.schemas import (
    AutoOrderEvaluateRequest,
    AutoOrderEvaluateResponse,
    ProductPriceHistoryResponse,
    WatchdogConsentRequest,
    WatchdogConsentResponse,
    WatchdogPollRequest,
    WatchdogPollRunRead,
    WatchdogRecommendationResponse,
    WatchdogStatusResponse,
    WatchRuleActionRequest,
    WatchRuleCreateRequest,
    WatchRuleEventRead,
    WatchRuleRead,
    WatchRuleUpdateRequest,
)
from app.modules.watchdog.service import PriceRestockWatchdogService

router = APIRouter(prefix="/watchdog", tags=["7. Deterministic Guardrail & Cart Ledger"])


def _get_service(request: Request) -> PriceRestockWatchdogService:
    svc = getattr(request.app.state, "watchdog_service", None)
    if svc is None:
        svc = PriceRestockWatchdogService(settings=getattr(request.app.state, "settings", None))
        request.app.state.watchdog_service = svc
    return svc


@router.post(
    "/rules",
    response_model=WatchRuleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a persistent price-drop or restock watch rule",
)
async def create_watch_rule(
    payload: WatchRuleCreateRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).create_rule(session, payload)


@router.get(
    "/rules",
    response_model=list[WatchRuleRead],
    summary="List watch rules for a shopper",
)
async def list_watch_rules(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[WatchRuleRead]:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).list_rules(
        session, user_id=user_id, status_filter=status_filter
    )


@router.get(
    "/rules/{rule_id}",
    response_model=WatchRuleRead,
    summary="Retrieve a single watch rule with ownership check",
)
async def get_watch_rule(
    rule_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).get_rule(session, rule_id=rule_id, user_id=user_id)


@router.patch(
    "/rules/{rule_id}",
    response_model=WatchRuleRead,
    summary="Update a watch rule's target price, channels, expiry, or pre-auth settings",
)
async def update_watch_rule(
    rule_id: uuid.UUID,
    payload: WatchRuleUpdateRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).update_rule(session, rule_id=rule_id, payload=payload)


@router.post(
    "/rules/{rule_id}/pause",
    response_model=WatchRuleRead,
    summary="Pause an active watch rule so polling skips it",
)
async def pause_watch_rule(
    rule_id: uuid.UUID,
    payload: WatchRuleActionRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).pause_rule(session, rule_id=rule_id, payload=payload)


@router.post(
    "/rules/{rule_id}/resume",
    response_model=WatchRuleRead,
    summary="Resume a paused or triggered watch rule",
)
async def resume_watch_rule(
    rule_id: uuid.UUID,
    payload: WatchRuleActionRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).resume_rule(session, rule_id=rule_id, payload=payload)


@router.delete(
    "/rules/{rule_id}",
    response_model=WatchRuleRead,
    summary="Cancel/delete a watch rule",
)
async def delete_watch_rule(
    rule_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchRuleRead:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).delete_rule(session, rule_id=rule_id, user_id=user_id)


@router.get(
    "/rules/{rule_id}/events",
    response_model=list[WatchRuleEventRead],
    summary="View append-only polling, lifecycle, and trigger events for a watch rule",
)
async def list_watch_rule_events(
    rule_id: uuid.UUID,
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[WatchRuleEventRead]:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).list_rule_events(
        session, rule_id=rule_id, user_id=user_id, limit=limit
    )


@router.get(
    "/products/{product_id}/price-history",
    response_model=ProductPriceHistoryResponse,
    summary="View recorded price & stock history with advisory buy/wait recommendation",
)
async def get_product_price_history(
    product_id: uuid.UUID,
    session: DbSession,
    request: Request,
    product_variant_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
) -> ProductPriceHistoryResponse:
    return await _get_service(request).get_product_price_history(
        session, product_id=product_id, product_variant_id=product_variant_id, limit=limit
    )


@router.get(
    "/status",
    response_model=WatchdogStatusResponse,
    summary="View watchdog worker health, rule counts, and recent poll runs",
)
async def get_watchdog_status(
    session: DbSession,
    request: Request,
) -> WatchdogStatusResponse:
    worker = getattr(request.app.state, "watchdog_worker", None)
    running = bool(worker and worker.is_running)
    return await _get_service(request).get_watchdog_status(session, worker_running=running)


@router.post(
    "/poll",
    response_model=WatchdogPollRunRead,
    summary="Execute an on-demand watchdog poll cycle with stale lease recovery",
)
async def trigger_watchdog_poll(
    session: DbSession,
    request: Request,
    payload: WatchdogPollRequest | None = None,
) -> WatchdogPollRunRead:
    return await _get_service(request).run_poll_cycle(session, payload)


@router.post(
    "/worker/restart",
    summary="Restart local watchdog worker and recover any stale pending rule leases",
)
async def restart_watchdog_worker(
    session: DbSession,
    request: Request,
) -> dict[str, int | bool]:
    worker = getattr(request.app.state, "watchdog_worker", None)
    if worker is not None:
        recovered = await worker.restart()
        return {"restarted": True, "recovered_stale_locks": recovered, "running": worker.is_running}
    recovered = await _get_service(request).recover_stale_work(session)
    return {"restarted": True, "recovered_stale_locks": recovered, "running": False}


@router.post(
    "/rules/{rule_id}/auto-order/evaluate",
    response_model=AutoOrderEvaluateResponse,
    summary="Enforce auto-order authorization boundaries (strictly blocks unauthorized purchases)",
)
async def evaluate_auto_order(
    rule_id: uuid.UUID,
    payload: AutoOrderEvaluateRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> AutoOrderEvaluateResponse:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).evaluate_auto_order_authorization(
        session, rule_id=rule_id, payload=payload
    )


@router.post(
    "/consent",
    response_model=WatchdogConsentResponse,
    summary="Grant or revoke purpose-specific MARKETING_WHATSAPP DPDP consent for price alerts",
)
async def set_watchdog_whatsapp_consent(
    payload: WatchdogConsentRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchdogConsentResponse:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_service(request).set_whatsapp_consent(session, payload)


@router.get(
    "/notifications",
    response_model=list[NotificationRead],
    summary="View price-drop and restock notification delivery status",
)
async def list_watchdog_notifications(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[NotificationRead]:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).list_watchdog_notifications(
        session, user_id=user_id, limit=limit
    )


@router.get(
    "/recommendations",
    response_model=WatchdogRecommendationResponse,
    summary="Advisory summary of triggered alerts, price history, and buy/wait recommendations",
)
async def get_watchdog_recommendations(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> WatchdogRecommendationResponse:
    assert_actor_owns_user(auth, user_id)
    return await _get_service(request).build_agent_recommendation(session, user_id=user_id)
