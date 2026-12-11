from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ConflictError, GuardrailViolationError, NotFoundError
from app.db.base import utc_now
from app.domains.catalog.models import Inventory, Product, ProductPrice, ProductVariant
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.operations.models import AuditLog, Notification, PriceAlert
from app.domains.post_purchase.schemas import NotificationRead
from app.domains.users.models import User, UserConsent
from app.domains.watchdog.models import (
    PriceHistorySnapshot,
    WatchdogPollRun,
    WatchRuleEvent,
)
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    calculate_item_gst,
    calculate_merchant_shipping,
    quantize_inr,
)
from app.modules.post_purchase.notifications import NotificationDispatcher
from app.modules.watchdog.schemas import (
    AutoOrderEvaluateRequest,
    AutoOrderEvaluateResponse,
    PriceHistoryPointRead,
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

WATCHDOG_WHATSAPP_CONSENT = "MARKETING_WHATSAPP"


class PriceRestockWatchdogService:
    """Deterministic price-drop & restock watchdog engine with durable PG lease locking."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        notifications: NotificationDispatcher | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._notifications = notifications or NotificationDispatcher()

    # ------------------------------------------------------------------
    # Live Catalog Inspection (Never Fabricates Prices or Inventory)
    # ------------------------------------------------------------------

    async def _fetch_best_live_offer(
        self,
        session: AsyncSession,
        *,
        product_id: uuid.UUID,
        product_variant_id: uuid.UUID | None,
        merchant_id: uuid.UUID | None,
    ) -> tuple[Product, ProductVariant, Merchant, ProductPrice, Inventory | None] | None:
        product = await session.get(Product, product_id)
        if product is None or product.deleted_at is not None or not product.is_active:
            return None

        variant_stmt = select(ProductVariant).where(
            ProductVariant.product_id == product_id,
            ProductVariant.deleted_at.is_(None),
            ProductVariant.is_active.is_(True),
        )
        if product_variant_id is not None:
            variant_stmt = variant_stmt.where(ProductVariant.id == product_variant_id)
        variants = list((await session.execute(variant_stmt)).scalars().all())
        if not variants:
            return None

        variant_by_id = {v.id: v for v in variants}
        price_stmt = select(ProductPrice).where(
            ProductPrice.product_variant_id.in_(list(variant_by_id.keys())),
            ProductPrice.is_active.is_(True),
        )
        if merchant_id is not None:
            price_stmt = price_stmt.where(ProductPrice.merchant_id == merchant_id)
        prices = list((await session.execute(price_stmt)).scalars().all())
        if not prices:
            return None

        m_ids = list({p.merchant_id for p in prices})
        merchants = {
            m.id: m
            for m in (
                await session.execute(
                    select(Merchant).where(
                        Merchant.id.in_(m_ids),
                        Merchant.deleted_at.is_(None),
                        Merchant.status == "ACTIVE",
                    )
                )
            )
            .scalars()
            .all()
        }
        invs = {
            (inv.product_variant_id, inv.merchant_id): inv
            for inv in (
                await session.execute(
                    select(Inventory).where(
                        Inventory.product_variant_id.in_(list(variant_by_id.keys())),
                        Inventory.merchant_id.in_(m_ids),
                    )
                )
            )
            .scalars()
            .all()
        }

        candidates: list[
            tuple[bool, Decimal, ProductVariant, Merchant, ProductPrice, Inventory | None]
        ] = []
        for p in prices:
            m = merchants.get(p.merchant_id)
            v = variant_by_id.get(p.product_variant_id)
            if m is None or v is None:
                continue
            inv = invs.get((v.id, m.id))
            in_stock = inv is not None and inv.available_quantity > 0
            candidates.append((in_stock, quantize_inr(p.selling_price), v, m, p, inv))

        if not candidates:
            return None

        # Prefer in-stock offers first, then lowest live selling price
        candidates.sort(key=lambda c: (0 if c[0] else 1, c[1], c[3].code))
        _, _, best_v, best_m, best_p, best_inv = candidates[0]
        return product, best_v, best_m, best_p, best_inv

    async def _serialize_rule(self, session: AsyncSession, alert: PriceAlert) -> WatchRuleRead:
        product = await session.get(Product, alert.product_id)
        variant = (
            await session.get(ProductVariant, alert.product_variant_id)
            if alert.product_variant_id
            else None
        )
        merchant = await session.get(Merchant, alert.merchant_id) if alert.merchant_id else None
        return WatchRuleRead(
            id=alert.id,
            user_id=alert.user_id,
            product_id=alert.product_id,
            product_name=product.name if product else None,
            product_brand=product.brand if product else None,
            product_variant_id=alert.product_variant_id,
            variant_name=variant.variant_name if variant else None,
            sku=variant.sku if variant else None,
            merchant_id=alert.merchant_id,
            merchant_name=merchant.name if merchant else None,
            rule_type=alert.rule_type,
            target_price=alert.target_price,
            currency=alert.currency,
            notification_channels=list(alert.notification_channels or ["IN_APP"]),
            status=alert.status,
            expires_at=alert.expires_at,
            last_checked_price=alert.last_checked_price,
            last_checked_at=alert.last_checked_at,
            last_in_stock=alert.last_in_stock,
            last_triggered_price=alert.last_triggered_price,
            last_triggered_stock=alert.last_triggered_stock,
            trigger_count=alert.trigger_count,
            retry_count=alert.retry_count,
            last_error=alert.last_error,
            auto_order_enabled=alert.auto_order_enabled,
            auto_order_max_inr=alert.auto_order_max_inr,
            auto_order_consent_confirmed=alert.auto_order_consent_confirmed,
            auto_order_available=self._settings.auto_order_payment_auth_enabled,
            triggered_at=alert.triggered_at,
            created_at=alert.created_at,
            updated_at=alert.updated_at,
        )

    async def _load_owned_rule(
        self,
        session: AsyncSession,
        rule_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> PriceAlert:
        stmt = select(PriceAlert).where(PriceAlert.id == rule_id)
        if for_update:
            stmt = stmt.with_for_update()
        alert = (await session.execute(stmt)).scalar_one_or_none()
        if alert is None:
            raise NotFoundError(f"Watch rule '{rule_id}' was not found.")
        if alert.user_id != user_id:
            raise AppError(
                "You are not authorized to access or modify this watch rule.",
                error_code="WATCH_RULE_OWNERSHIP_DENIED",
                status_code=403,
            )
        return alert

    # ------------------------------------------------------------------
    # Rule CRUD & Lifecycle
    # ------------------------------------------------------------------

    async def create_rule(
        self, session: AsyncSession, payload: WatchRuleCreateRequest
    ) -> WatchRuleRead:
        user = await session.get(User, payload.user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{payload.user_id}' was not found.")

        product = await session.get(Product, payload.product_id)
        if product is None or product.deleted_at is not None:
            raise NotFoundError(f"Product '{payload.product_id}' was not found.")

        if payload.product_variant_id is not None:
            variant = await session.get(ProductVariant, payload.product_variant_id)
            if (
                variant is None
                or variant.product_id != product.id
                or variant.deleted_at is not None
            ):
                raise NotFoundError(
                    f"Product variant '{payload.product_variant_id}' was not found."
                )

        if payload.merchant_id is not None:
            merchant = await session.get(Merchant, payload.merchant_id)
            if merchant is None or merchant.deleted_at is not None:
                raise NotFoundError(f"Merchant '{payload.merchant_id}' was not found.")

        # Per-user active/paused rule limit
        active_count = int(
            (
                await session.execute(
                    select(func.count(PriceAlert.id)).where(
                        PriceAlert.user_id == payload.user_id,
                        PriceAlert.status.in_(["ACTIVE", "PAUSED"]),
                    )
                )
            ).scalar_one()
        )
        if active_count >= self._settings.watchdog_max_rules_per_user:
            raise AppError(
                f"Per-user watch limit ({self._settings.watchdog_max_rules_per_user}) reached.",
                error_code="WATCH_RULE_LIMIT_EXCEEDED",
                status_code=422,
            )

        # Duplicate-rule prevention for same user + product + variant + merchant + type
        dup_stmt = select(PriceAlert).where(
            PriceAlert.user_id == payload.user_id,
            PriceAlert.product_id == payload.product_id,
            PriceAlert.rule_type == payload.rule_type,
            PriceAlert.status.in_(["ACTIVE", "PAUSED"]),
        )
        if payload.product_variant_id is not None:
            dup_stmt = dup_stmt.where(PriceAlert.product_variant_id == payload.product_variant_id)
        else:
            dup_stmt = dup_stmt.where(PriceAlert.product_variant_id.is_(None))
        if payload.merchant_id is not None:
            dup_stmt = dup_stmt.where(PriceAlert.merchant_id == payload.merchant_id)
        else:
            dup_stmt = dup_stmt.where(PriceAlert.merchant_id.is_(None))
        if (await session.execute(dup_stmt)).scalar_one_or_none() is not None:
            raise ConflictError(
                "An active or paused watch rule already exists for this product, variant, "
                "merchant, and rule type.",
                details={"error_code": "DUPLICATE_WATCH_RULE"},
            )

        now = utc_now()
        expires_at = payload.expires_at or (now + timedelta(days=payload.expires_in_days or 30))

        # Capture baseline live offer (never fabricated)
        live_offer = await self._fetch_best_live_offer(
            session,
            product_id=payload.product_id,
            product_variant_id=payload.product_variant_id,
            merchant_id=payload.merchant_id,
        )
        init_price: Decimal | None = None
        init_in_stock: bool | None = None
        if live_offer is not None:
            _, best_v, best_m, best_p, best_inv = live_offer
            init_price = quantize_inr(best_p.selling_price)
            avail = best_inv.available_quantity if best_inv is not None else 0
            init_in_stock = avail > 0
            session.add(
                PriceHistorySnapshot(
                    product_id=product.id,
                    product_variant_id=best_v.id,
                    merchant_id=best_m.id,
                    selling_price=init_price,
                    mrp=quantize_inr(best_p.mrp),
                    currency=best_p.currency,
                    available_quantity=avail,
                    in_stock=init_in_stock,
                    source="WATCHDOG_POLL",
                    recorded_at=now,
                )
            )

        channels = list(dict.fromkeys(payload.notification_channels))
        alert = PriceAlert(
            user_id=payload.user_id,
            product_id=payload.product_id,
            product_variant_id=payload.product_variant_id,
            merchant_id=payload.merchant_id,
            rule_type=payload.rule_type,
            target_price=quantize_inr(payload.target_price) if payload.target_price else None,
            currency="INR",
            notification_channels=channels,
            status="ACTIVE",
            expires_at=expires_at,
            last_checked_price=init_price,
            last_checked_at=now if live_offer else None,
            last_in_stock=init_in_stock,
            auto_order_enabled=payload.auto_order_enabled,
            auto_order_max_inr=(
                quantize_inr(payload.auto_order_max_inr) if payload.auto_order_max_inr else None
            ),
            auto_order_consent_confirmed=payload.auto_order_consent_confirmed,
            auto_order_payment_auth_ref=payload.auto_order_payment_auth_ref,
        )
        session.add(alert)
        await session.flush()

        session.add(
            WatchRuleEvent(
                alert_id=alert.id,
                user_id=payload.user_id,
                event_type="CREATED",
                merchant_id=payload.merchant_id,
                current_price=init_price,
                current_in_stock=init_in_stock,
                trigger_reason=(
                    f"Created {payload.rule_type} watch rule"
                    + (f" with target INR {alert.target_price}" if alert.target_price else "")
                ),
                metadata_json={"channels": channels},
            )
        )
        await session.commit()
        await session.refresh(alert)
        return await self._serialize_rule(session, alert)

    async def list_rules(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        status_filter: str | None = None,
    ) -> list[WatchRuleRead]:
        stmt = (
            select(PriceAlert)
            .where(PriceAlert.user_id == user_id)
            .order_by(PriceAlert.created_at.desc())
        )
        if status_filter:
            stmt = stmt.where(PriceAlert.status == status_filter.upper())
        rows = list((await session.execute(stmt)).scalars().all())
        return [await self._serialize_rule(session, r) for r in rows]

    async def get_rule(
        self, session: AsyncSession, *, rule_id: uuid.UUID, user_id: uuid.UUID
    ) -> WatchRuleRead:
        alert = await self._load_owned_rule(session, rule_id, user_id)
        return await self._serialize_rule(session, alert)

    async def update_rule(
        self, session: AsyncSession, *, rule_id: uuid.UUID, payload: WatchRuleUpdateRequest
    ) -> WatchRuleRead:
        alert = await self._load_owned_rule(session, rule_id, payload.user_id, for_update=True)
        if alert.status in {"CANCELLED", "EXPIRED"}:
            raise ConflictError(f"Cannot update watch rule in terminal status '{alert.status}'.")

        if payload.target_price is not None:
            alert.target_price = quantize_inr(payload.target_price)
            # Re-arm triggered price rule if user updates target price
            if alert.status == "TRIGGERED":
                alert.status = "ACTIVE"
        if payload.merchant_id is not None:
            alert.merchant_id = payload.merchant_id
        if payload.notification_channels is not None and payload.notification_channels:
            alert.notification_channels = list(dict.fromkeys(payload.notification_channels))
        if payload.expires_at is not None:
            alert.expires_at = payload.expires_at
        if payload.auto_order_enabled is not None:
            if payload.auto_order_enabled:
                consent_ok = (
                    payload.auto_order_consent_confirmed
                    if payload.auto_order_consent_confirmed is not None
                    else alert.auto_order_consent_confirmed
                )
                cap_ok = payload.auto_order_max_inr or alert.auto_order_max_inr
                if not consent_ok or cap_ok is None:
                    raise AppError(
                        "Auto-order pre-authorization requires explicit consent confirmation "
                        "and a maximum INR spending cap.",
                        error_code="AUTO_ORDER_CONFIG_INVALID",
                        status_code=422,
                    )
            alert.auto_order_enabled = payload.auto_order_enabled
        if payload.auto_order_max_inr is not None:
            alert.auto_order_max_inr = quantize_inr(payload.auto_order_max_inr)
        if payload.auto_order_consent_confirmed is not None:
            alert.auto_order_consent_confirmed = payload.auto_order_consent_confirmed
        if payload.auto_order_payment_auth_ref is not None:
            alert.auto_order_payment_auth_ref = payload.auto_order_payment_auth_ref

        session.add(
            WatchRuleEvent(
                alert_id=alert.id,
                user_id=payload.user_id,
                event_type="UPDATED",
                current_price=alert.last_checked_price,
                trigger_reason="Shopper updated watch rule parameters.",
            )
        )
        await session.commit()
        await session.refresh(alert)
        return await self._serialize_rule(session, alert)

    async def pause_rule(
        self, session: AsyncSession, *, rule_id: uuid.UUID, payload: WatchRuleActionRequest
    ) -> WatchRuleRead:
        alert = await self._load_owned_rule(session, rule_id, payload.user_id, for_update=True)
        if alert.status not in {"ACTIVE", "TRIGGERED"}:
            raise ConflictError(f"Cannot pause rule from status '{alert.status}'.")
        alert.status = "PAUSED"
        alert.locked_by_worker = None
        alert.locked_until = None
        session.add(
            WatchRuleEvent(
                alert_id=alert.id,
                user_id=payload.user_id,
                event_type="PAUSED",
                trigger_reason=payload.reason or "Paused by shopper.",
            )
        )
        await session.commit()
        await session.refresh(alert)
        return await self._serialize_rule(session, alert)

    async def resume_rule(
        self, session: AsyncSession, *, rule_id: uuid.UUID, payload: WatchRuleActionRequest
    ) -> WatchRuleRead:
        alert = await self._load_owned_rule(session, rule_id, payload.user_id, for_update=True)
        if alert.status not in {"PAUSED", "TRIGGERED"}:
            raise ConflictError(f"Cannot resume rule from status '{alert.status}'.")
        if alert.expires_at is not None and alert.expires_at <= utc_now():
            alert.status = "EXPIRED"
            await session.commit()
            raise ConflictError("Watch rule has expired and cannot be resumed.")
        alert.status = "ACTIVE"
        alert.retry_count = 0
        alert.last_error = None
        session.add(
            WatchRuleEvent(
                alert_id=alert.id,
                user_id=payload.user_id,
                event_type="RESUMED",
                trigger_reason=payload.reason or "Resumed by shopper.",
            )
        )
        await session.commit()
        await session.refresh(alert)
        return await self._serialize_rule(session, alert)

    async def delete_rule(
        self, session: AsyncSession, *, rule_id: uuid.UUID, user_id: uuid.UUID
    ) -> WatchRuleRead:
        alert = await self._load_owned_rule(session, rule_id, user_id, for_update=True)
        alert.status = "CANCELLED"
        alert.locked_by_worker = None
        alert.locked_until = None
        session.add(
            WatchRuleEvent(
                alert_id=alert.id,
                user_id=user_id,
                event_type="CANCELLED",
                trigger_reason="Deleted/cancelled by shopper.",
            )
        )
        await session.commit()
        await session.refresh(alert)
        return await self._serialize_rule(session, alert)

    # ------------------------------------------------------------------
    # Consent & Notifications
    # ------------------------------------------------------------------

    async def set_whatsapp_consent(
        self, session: AsyncSession, payload: WatchdogConsentRequest
    ) -> WatchdogConsentResponse:
        user = await session.get(User, payload.user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError(f"User '{payload.user_id}' was not found.")
        now = utc_now()
        existing = (
            await session.execute(
                select(UserConsent).where(
                    UserConsent.user_id == payload.user_id,
                    UserConsent.consent_type == WATCHDOG_WHATSAPP_CONSENT,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = UserConsent(
                user_id=payload.user_id,
                consent_type=WATCHDOG_WHATSAPP_CONSENT,
                granted=payload.granted,
                granted_at=now if payload.granted else None,
                revoked_at=None if payload.granted else now,
                source_channel=payload.source_channel,
                consent_version="v1.0-dpdp-watchdog",
            )
            session.add(existing)
        else:
            existing.granted = payload.granted
            if payload.granted:
                existing.granted_at = now
                existing.revoked_at = None
            else:
                existing.revoked_at = now
            existing.source_channel = payload.source_channel
        await session.commit()
        return WatchdogConsentResponse(
            user_id=payload.user_id,
            consent_type=WATCHDOG_WHATSAPP_CONSENT,
            granted=payload.granted,
            updated_at=now,
        )

    async def list_watchdog_notifications(
        self, session: AsyncSession, *, user_id: uuid.UUID, limit: int = 50
    ) -> list[NotificationRead]:
        rows = list(
            (
                await session.execute(
                    select(Notification)
                    .where(
                        Notification.user_id == user_id,
                        Notification.notification_type.in_(["PRICE_DROP_ALERT", "RESTOCK_ALERT"]),
                    )
                    .order_by(Notification.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [NotificationRead.model_validate(r) for r in rows]

    # ------------------------------------------------------------------
    # Durable Polling, Concurrency Locking & Restart Recovery
    # ------------------------------------------------------------------

    async def recover_stale_work(self, session: AsyncSession) -> int:
        """Recover abandoned leases and RUNNING poll runs left behind after an app restart."""
        now = utc_now()
        stale_alerts = list(
            (
                await session.execute(
                    select(PriceAlert)
                    .where(
                        PriceAlert.status == "ACTIVE",
                        PriceAlert.locked_until.is_not(None),
                        PriceAlert.locked_until <= now,
                    )
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for alert in stale_alerts:
            alert.locked_by_worker = None
            alert.locked_until = None

        stale_runs = list(
            (
                await session.execute(
                    select(WatchdogPollRun).where(
                        WatchdogPollRun.status == "RUNNING",
                        WatchdogPollRun.started_at
                        <= now - timedelta(seconds=self._settings.watchdog_lease_seconds),
                    )
                )
            )
            .scalars()
            .all()
        )
        for run in stale_runs:
            run.status = "RECOVERED"
            run.completed_at = now
            run.error_summary = "Recovered after worker restart or lease timeout."

        if stale_alerts or stale_runs:
            await session.commit()
        return len(stale_alerts)

    async def run_poll_cycle(
        self,
        session: AsyncSession,
        payload: WatchdogPollRequest | None = None,
        *,
        simulate_error_rule_id: uuid.UUID | None = None,
    ) -> WatchdogPollRunRead:
        req = payload or WatchdogPollRequest()
        worker_id = req.worker_id or f"watchdog-{uuid.uuid4().hex[:8]}"
        batch_size = req.batch_size or self._settings.watchdog_batch_size
        now = utc_now()
        lease_until = now + timedelta(seconds=self._settings.watchdog_lease_seconds)

        recovered = await self.recover_stale_work(session)

        poll_run = WatchdogPollRun(
            worker_id=worker_id,
            trigger_source=req.trigger_source,
            status="RUNNING",
            recovered_stale_locks=recovered,
            started_at=now,
        )
        session.add(poll_run)
        await session.flush()
        poll_run_id = poll_run.id

        # Claim active unlocked rules using PostgreSQL FOR UPDATE SKIP LOCKED
        claim_stmt = (
            select(PriceAlert)
            .where(
                PriceAlert.status == "ACTIVE",
                or_(PriceAlert.locked_until.is_(None), PriceAlert.locked_until <= now),
            )
            .order_by(func.coalesce(PriceAlert.last_checked_at, PriceAlert.created_at).asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        claimed_rules = list((await session.execute(claim_stmt)).scalars().all())
        claimed_ids: list[uuid.UUID] = []
        for rule in claimed_rules:
            rule.locked_by_worker = worker_id
            rule.locked_until = lease_until
            claimed_ids.append(rule.id)

        poll_run.rules_claimed = len(claimed_ids)
        await session.commit()

        processed = 0
        triggered = 0
        errors = 0
        error_msgs: list[str] = []

        for rule_id in claimed_ids:
            try:
                did_trigger = await self._evaluate_claimed_rule(
                    session,
                    rule_id=rule_id,
                    worker_id=worker_id,
                    simulate_error=(simulate_error_rule_id == rule_id),
                )
                processed += 1
                if did_trigger:
                    triggered += 1
            except Exception as exc:
                errors += 1
                error_msgs.append(f"{rule_id}: {exc}")
                await session.rollback()
                failed_rule = await session.get(PriceAlert, rule_id)
                if failed_rule is not None:
                    failed_rule.retry_count += 1
                    failed_rule.last_error = str(exc)[:500]
                    failed_rule.locked_by_worker = None
                    failed_rule.locked_until = None
                    if failed_rule.retry_count >= self._settings.watchdog_max_retries:
                        failed_rule.status = "PAUSED"
                    session.add(
                        WatchRuleEvent(
                            alert_id=failed_rule.id,
                            user_id=failed_rule.user_id,
                            event_type="POLL_FAILED",
                            worker_id=worker_id,
                            trigger_reason=(
                                f"Polling failed (attempt {failed_rule.retry_count}): {exc}"
                            ),
                        )
                    )
                    await session.commit()

        refreshed_run = await session.get(WatchdogPollRun, poll_run_id)
        assert refreshed_run is not None
        refreshed_run.rules_processed = processed
        refreshed_run.alerts_triggered = triggered
        refreshed_run.errors_count = errors
        refreshed_run.status = "COMPLETED" if errors == 0 or processed > 0 else "FAILED"
        refreshed_run.completed_at = utc_now()
        refreshed_run.error_summary = "; ".join(error_msgs)[:500] if error_msgs else None
        await session.commit()
        await session.refresh(refreshed_run)
        return WatchdogPollRunRead.model_validate(refreshed_run)

    async def _evaluate_claimed_rule(
        self,
        session: AsyncSession,
        *,
        rule_id: uuid.UUID,
        worker_id: str,
        simulate_error: bool = False,
    ) -> bool:
        alert = (
            await session.execute(
                select(PriceAlert).where(PriceAlert.id == rule_id).with_for_update()
            )
        ).scalar_one_or_none()
        if alert is None or alert.status != "ACTIVE":
            return False

        if simulate_error:
            raise RuntimeError("Simulated transient watchdog polling failure")

        now = utc_now()
        # 1. Expiry transition check
        if alert.expires_at is not None and alert.expires_at <= now:
            alert.status = "EXPIRED"
            alert.locked_by_worker = None
            alert.locked_until = None
            session.add(
                WatchRuleEvent(
                    alert_id=alert.id,
                    user_id=alert.user_id,
                    event_type="EXPIRED",
                    worker_id=worker_id,
                    trigger_reason="Watch rule reached its configured expiry timestamp.",
                )
            )
            await session.commit()
            return False

        offer = await self._fetch_best_live_offer(
            session,
            product_id=alert.product_id,
            product_variant_id=alert.product_variant_id,
            merchant_id=alert.merchant_id,
        )
        if offer is None:
            alert.last_checked_at = now
            alert.locked_by_worker = None
            alert.locked_until = None
            await session.commit()
            return False

        product, best_v, best_m, best_p, best_inv = offer
        current_price = quantize_inr(best_p.selling_price)
        avail_qty = best_inv.available_quantity if best_inv is not None else 0
        current_in_stock = avail_qty > 0
        previous_price = alert.last_checked_price
        previous_in_stock = alert.last_in_stock

        # Persist price/stock history snapshot
        session.add(
            PriceHistorySnapshot(
                product_id=product.id,
                product_variant_id=best_v.id,
                merchant_id=best_m.id,
                selling_price=current_price,
                mrp=quantize_inr(best_p.mrp),
                currency=best_p.currency,
                available_quantity=avail_qty,
                in_stock=current_in_stock,
                source="WATCHDOG_POLL",
                recorded_at=now,
            )
        )

        price_triggered = False
        restock_triggered = False

        # 2. Price-drop check (boundary <= target_price, in stock, no duplicate for unchanged price)
        if alert.rule_type in {"PRICE_DROP", "BOTH"} and alert.target_price is not None:
            if current_in_stock and current_price <= alert.target_price:
                if alert.last_triggered_price is None or current_price < alert.last_triggered_price:
                    price_triggered = True

        # 3. Restock check (strict transition from unavailable -> available)
        if alert.rule_type in {"RESTOCK", "BOTH"}:
            if previous_in_stock is False and current_in_stock is True:
                restock_triggered = True

        did_trigger = price_triggered or restock_triggered
        channels = list(alert.notification_channels or ["IN_APP"])

        if price_triggered:
            dedup_key = f"WATCH_PRICE:{alert.id}:{current_price}:{best_m.id}"
            reason = (
                f"Price dropped to INR {current_price} at {best_m.name} "
                f"(target <= INR {alert.target_price}"
                + (f", previous INR {previous_price}" if previous_price is not None else "")
                + ")."
            )
            session.add(
                WatchRuleEvent(
                    alert_id=alert.id,
                    user_id=alert.user_id,
                    event_type="PRICE_DROP_TRIGGERED",
                    merchant_id=best_m.id,
                    previous_price=previous_price,
                    current_price=current_price,
                    previous_in_stock=previous_in_stock,
                    current_in_stock=current_in_stock,
                    trigger_reason=reason,
                    idempotency_key=dedup_key,
                    worker_id=worker_id,
                    metadata_json={
                        "product_name": product.name,
                        "merchant_name": best_m.name,
                        "sku": best_v.sku,
                        "target_price": str(alert.target_price),
                    },
                )
            )
            await self._notifications.dispatch_event(
                session,
                user_id=alert.user_id,
                notification_type="PRICE_DROP_ALERT",
                title=f"Price Drop Alert: {product.name}",
                body=(
                    f"{product.name} ({best_v.variant_name}) is now INR {current_price} "
                    f"at {best_m.name}. {reason}"
                ),
                dedup_base_key=dedup_key,
                reference_type="price_alert",
                reference_id=str(alert.id),
                metadata={
                    "product_id": str(product.id),
                    "product_name": product.name,
                    "merchant_id": str(best_m.id),
                    "merchant_name": best_m.name,
                    "previous_price_inr": str(previous_price) if previous_price else None,
                    "current_price_inr": str(current_price),
                    "target_price_inr": str(alert.target_price),
                    "trigger_reason": reason,
                },
                channels=channels,
                whatsapp_consent_types=(WATCHDOG_WHATSAPP_CONSENT,),
            )
            alert.last_triggered_price = current_price

        if restock_triggered:
            dedup_key = f"WATCH_RESTOCK:{alert.id}:{alert.trigger_count + 1}:{best_m.id}"
            reason = (
                f"{product.name} ({best_v.variant_name}) is back in stock at {best_m.name} "
                f"({avail_qty} units available at INR {current_price})."
            )
            session.add(
                WatchRuleEvent(
                    alert_id=alert.id,
                    user_id=alert.user_id,
                    event_type="RESTOCK_TRIGGERED",
                    merchant_id=best_m.id,
                    previous_price=previous_price,
                    current_price=current_price,
                    previous_in_stock=previous_in_stock,
                    current_in_stock=current_in_stock,
                    trigger_reason=reason,
                    idempotency_key=dedup_key,
                    worker_id=worker_id,
                    metadata_json={
                        "product_name": product.name,
                        "merchant_name": best_m.name,
                        "sku": best_v.sku,
                        "available_quantity": avail_qty,
                    },
                )
            )
            await self._notifications.dispatch_event(
                session,
                user_id=alert.user_id,
                notification_type="RESTOCK_ALERT",
                title=f"Back in Stock: {product.name}",
                body=reason,
                dedup_base_key=dedup_key,
                reference_type="price_alert",
                reference_id=str(alert.id),
                metadata={
                    "product_id": str(product.id),
                    "product_name": product.name,
                    "merchant_id": str(best_m.id),
                    "merchant_name": best_m.name,
                    "previous_price_inr": str(previous_price) if previous_price else None,
                    "current_price_inr": str(current_price),
                    "available_quantity": avail_qty,
                    "trigger_reason": reason,
                },
                channels=channels,
                whatsapp_consent_types=(WATCHDOG_WHATSAPP_CONSENT,),
            )
            alert.last_triggered_stock = True

        alert.last_checked_price = current_price
        alert.last_checked_at = now
        alert.last_in_stock = current_in_stock
        alert.retry_count = 0
        alert.last_error = None
        alert.locked_by_worker = None
        alert.locked_until = None

        if did_trigger:
            alert.status = "TRIGGERED"
            alert.triggered_at = now
            alert.trigger_count += 1
        else:
            session.add(
                WatchRuleEvent(
                    alert_id=alert.id,
                    user_id=alert.user_id,
                    event_type="POLL_CHECKED",
                    merchant_id=best_m.id,
                    previous_price=previous_price,
                    current_price=current_price,
                    previous_in_stock=previous_in_stock,
                    current_in_stock=current_in_stock,
                    trigger_reason="Condition not met or unchanged; no alert sent.",
                    worker_id=worker_id,
                )
            )

        await session.commit()
        return did_trigger

    # ------------------------------------------------------------------
    # Auto-Order Authorization Safety Boundary
    # ------------------------------------------------------------------

    async def evaluate_auto_order_authorization(
        self,
        session: AsyncSession,
        *,
        rule_id: uuid.UUID,
        payload: AutoOrderEvaluateRequest,
    ) -> AutoOrderEvaluateResponse:
        """Strict guardrail: never allows ordinary alerts or unbacked auto-orders to buy."""
        alert = await self._load_owned_rule(session, rule_id, payload.user_id)

        async def _block(code: str, message: str, live_total: Decimal | None = None) -> None:
            session.add(
                WatchRuleEvent(
                    alert_id=alert.id,
                    user_id=payload.user_id,
                    event_type="AUTO_ORDER_BLOCKED",
                    current_price=live_total,
                    trigger_reason=f"[{code}] {message}",
                    metadata_json={"actor_type": payload.actor_type},
                )
            )
            session.add(
                AuditLog(
                    actor_type="AGENT" if payload.actor_type in {"AGENT", "LLM"} else "SYSTEM",
                    actor_id=str(payload.user_id),
                    action="AUTO_ORDER_BLOCKED",
                    resource_type="price_alert",
                    resource_id=str(alert.id),
                    metadata_json={"code": code, "message": message},
                )
            )
            await session.commit()
            raise GuardrailViolationError(message, details={"blocked_reason_code": code})

        if not alert.auto_order_enabled or not alert.auto_order_consent_confirmed:
            await _block(
                "AUTO_ORDER_NOT_AUTHORIZED",
                "Ordinary price/restock alerts are never purchase authorizations. Explicit "
                "auto-order pre-authorization and spending limit confirmation are required.",
            )

        if alert.auto_order_max_inr is None:
            await _block(
                "AUTO_ORDER_SPEND_CAP_MISSING",
                "A maximum INR spending cap is required for auto-order evaluation.",
            )

        # Revalidate live price, stock, GST, and merchant shipping deterministically
        offer = await self._fetch_best_live_offer(
            session,
            product_id=alert.product_id,
            product_variant_id=alert.product_variant_id,
            merchant_id=alert.merchant_id,
        )
        if offer is None:
            await _block("AUTO_ORDER_OFFER_UNAVAILABLE", "No active merchant offer found.")
        assert offer is not None
        product, _, best_m, best_p, best_inv = offer
        if best_inv is None or best_inv.available_quantity < 1:
            await _block("AUTO_ORDER_OUT_OF_STOCK", "Item is currently out of stock.")

        tax = calculate_item_gst(
            unit_price_inr=best_p.selling_price,
            quantity=1,
            gst_rate_pct=product.gst_rate_pct,
            gst_inclusive=best_p.gst_inclusive,
        )
        if tax.error_code is not None:
            await _block("AUTO_ORDER_TAX_INVALID", tax.error_message or "Missing GST config.")

        m_setting = (
            await session.execute(
                select(MerchantSetting).where(MerchantSetting.merchant_id == best_m.id)
            )
        ).scalar_one_or_none()
        ship = calculate_merchant_shipping(
            merchant=best_m,
            merchant_setting=m_setting,
            merchant_subtotal_inr=tax.line_total_inr,
        )
        if ship.error_code is not None:
            await _block(
                "AUTO_ORDER_SHIPPING_INVALID",
                ship.error_message or "Missing merchant shipping config.",
            )

        live_total = quantize_inr(tax.line_total_inr + ship.shipping_charge_inr)
        if live_total > alert.auto_order_max_inr:
            await _block(
                "AUTO_ORDER_LIMIT_EXCEEDED",
                f"Live total INR {live_total} (incl. GST & shipping) exceeds configured "
                f"spending cap INR {alert.auto_order_max_inr}.",
                live_total=live_total,
            )

        if (
            not self._settings.auto_order_payment_auth_enabled
            or not alert.auto_order_payment_auth_ref
        ):
            await _block(
                "AUTO_ORDER_PAYMENT_AUTH_UNAVAILABLE",
                "Auto-order execution is DISABLED because no live UPI AutoPay / payment "
                "mandate authorization rail is configured. Complete checkout explicitly.",
                live_total=live_total,
            )

        if payload.actor_type != "USER" or not payload.explicit_checkout_confirmation:
            await _block(
                "EXPLICIT_CHECKOUT_CONFIRMATION_REQUIRED",
                "Agents and workers cannot bypass Step 5 explicit checkout confirmation.",
                live_total=live_total,
            )

        return AutoOrderEvaluateResponse(
            alert_id=alert.id,
            authorized=False,
            blocked_reason_code="MANUAL_CHECKOUT_REQUIRED",
            message="Pre-check passed; proceed to deterministic Checkout UI to confirm.",
            live_total_inr=live_total,
            auto_order_max_inr=alert.auto_order_max_inr,
            payment_auth_rail_available=self._settings.auto_order_payment_auth_enabled,
        )

    # ------------------------------------------------------------------
    # History, Events, Status & Advisory Agent Recommendations
    # ------------------------------------------------------------------

    async def list_rule_events(
        self, session: AsyncSession, *, rule_id: uuid.UUID, user_id: uuid.UUID, limit: int = 50
    ) -> list[WatchRuleEventRead]:
        await self._load_owned_rule(session, rule_id, user_id)
        rows = list(
            (
                await session.execute(
                    select(WatchRuleEvent)
                    .where(WatchRuleEvent.alert_id == rule_id)
                    .order_by(WatchRuleEvent.occurred_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [WatchRuleEventRead.model_validate(r) for r in rows]

    async def get_product_price_history(
        self,
        session: AsyncSession,
        *,
        product_id: uuid.UUID,
        product_variant_id: uuid.UUID | None = None,
        limit: int = 60,
    ) -> ProductPriceHistoryResponse:
        product = await session.get(Product, product_id)
        if product is None or product.deleted_at is not None:
            raise NotFoundError(f"Product '{product_id}' was not found.")

        stmt = (
            select(PriceHistorySnapshot)
            .where(PriceHistorySnapshot.product_id == product_id)
            .order_by(PriceHistorySnapshot.recorded_at.desc())
            .limit(limit)
        )
        if product_variant_id is not None:
            stmt = stmt.where(PriceHistorySnapshot.product_variant_id == product_variant_id)
        rows = list((await session.execute(stmt)).scalars().all())

        m_ids = list({r.merchant_id for r in rows})
        m_names = {}
        if m_ids:
            m_names = {
                m.id: m.name
                for m in (await session.execute(select(Merchant).where(Merchant.id.in_(m_ids))))
                .scalars()
                .all()
            }

        live = await self._fetch_best_live_offer(
            session,
            product_id=product_id,
            product_variant_id=product_variant_id,
            merchant_id=None,
        )
        live_price = quantize_inr(live[3].selling_price) if live else None
        live_in_stock = bool(live and live[4] is not None and live[4].available_quantity > 0)

        prices = [quantize_inr(r.selling_price) for r in rows]
        if live_price is not None:
            prices.append(live_price)
        min_p = min(prices) if prices else None
        max_p = max(prices) if prices else None
        avg_p = (
            quantize_inr(sum(prices, Decimal("0.00")) / Decimal(len(prices))) if prices else None
        )

        if not live_in_stock:
            rec = "Currently out of stock. Set a RESTOCK watch rule to be notified when available."
        elif live_price is not None and min_p is not None and live_price <= min_p:
            rec = (
                f"BUY_SIGNAL: Live price INR {live_price} matches or beats the recorded "
                f"historical low (INR {min_p})."
            )
        elif live_price is not None and avg_p is not None and live_price < avg_p:
            rec = (
                f"GOOD_VALUE: Live price INR {live_price} is below the recorded average "
                f"(INR {avg_p}); historical low is INR {min_p}."
            )
        else:
            rec = (
                f"WAIT_SIGNAL: Live price INR {live_price} is at or above recorded average "
                f"(INR {avg_p}). Consider setting a target alert near INR {min_p}."
            )

        points = [
            PriceHistoryPointRead(
                id=r.id,
                product_id=r.product_id,
                product_variant_id=r.product_variant_id,
                merchant_id=r.merchant_id,
                merchant_name=m_names.get(r.merchant_id),
                selling_price=r.selling_price,
                mrp=r.mrp,
                currency=r.currency,
                available_quantity=r.available_quantity,
                in_stock=r.in_stock,
                source=r.source,
                recorded_at=r.recorded_at,
            )
            for r in reversed(rows)
        ]
        return ProductPriceHistoryResponse(
            product_id=product.id,
            product_name=product.name,
            current_lowest_price_inr=live_price,
            historical_min_price_inr=min_p,
            historical_max_price_inr=max_p,
            historical_avg_price_inr=avg_p,
            current_in_stock=live_in_stock,
            points=points,
            recommendation=rec,
        )

    async def get_watchdog_status(
        self, session: AsyncSession, *, worker_running: bool
    ) -> WatchdogStatusResponse:
        counts_rows = (
            await session.execute(
                select(PriceAlert.status, func.count(PriceAlert.id)).group_by(PriceAlert.status)
            )
        ).all()
        counts = {str(st): int(cnt) for st, cnt in counts_rows}

        recent_runs = list(
            (
                await session.execute(
                    select(WatchdogPollRun).order_by(WatchdogPollRun.started_at.desc()).limit(10)
                )
            )
            .scalars()
            .all()
        )
        return WatchdogStatusResponse(
            worker_running=worker_running,
            poll_interval_seconds=self._settings.watchdog_poll_interval_seconds,
            lease_seconds=self._settings.watchdog_lease_seconds,
            auto_order_payment_auth_enabled=self._settings.auto_order_payment_auth_enabled,
            rule_counts_by_status=counts,
            recent_poll_runs=[WatchdogPollRunRead.model_validate(r) for r in recent_runs],
        )

    async def build_agent_recommendation(
        self, session: AsyncSession, *, user_id: uuid.UUID
    ) -> WatchdogRecommendationResponse:
        rules = await self.list_rules(session, user_id=user_id)
        active = [r for r in rules if r.status == "ACTIVE"]
        triggered = [r for r in rules if r.status == "TRIGGERED"]
        recs: list[dict[str, Any]] = []
        for r in (triggered + active)[:5]:
            hist = await self.get_product_price_history(
                session, product_id=r.product_id, product_variant_id=r.product_variant_id, limit=20
            )
            events = await self.list_rule_events(session, rule_id=r.id, user_id=user_id, limit=3)
            latest_reason = events[0].trigger_reason if events else None
            recs.append(
                {
                    "rule_id": str(r.id),
                    "product_id": str(r.product_id),
                    "product_name": r.product_name,
                    "status": r.status,
                    "rule_type": r.rule_type,
                    "target_price_inr": str(r.target_price) if r.target_price else None,
                    "current_price_inr": (
                        str(hist.current_lowest_price_inr)
                        if hist.current_lowest_price_inr is not None
                        else None
                    ),
                    "historical_min_inr": (
                        str(hist.historical_min_price_inr)
                        if hist.historical_min_price_inr is not None
                        else None
                    ),
                    "in_stock": hist.current_in_stock,
                    "latest_trigger_explanation": latest_reason,
                    "recommendation": hist.recommendation,
                }
            )

        if not rules:
            summary = (
                "You have no price-drop or restock watch rules yet. Visit the Catalog or "
                "Watchlist page to set a target INR price or restock alert."
            )
        elif triggered:
            top = recs[0]
            summary = (
                f"You have {len(triggered)} triggered alert(s) and {len(active)} active rule(s). "
                f"Top alert: {top['product_name']} at INR {top['current_price_inr']} — "
                f"{top['recommendation']} (Advisory only; confirm explicitly in Checkout.)"
            )
        else:
            summary = (
                f"Monitoring {len(active)} active watch rule(s). No thresholds crossed yet; "
                "I will alert you as soon as a live price drops or stock returns."
            )

        return WatchdogRecommendationResponse(
            user_id=user_id,
            active_rule_count=len(active),
            triggered_rule_count=len(triggered),
            summary=summary,
            recommendations=recs,
        )
