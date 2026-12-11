from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, GuardrailViolationError, NotFoundError
from app.db.base import utc_now
from app.domains.cart.models import Cart, Coupon, CouponRedemption
from app.domains.catalog.models import Inventory
from app.domains.checkout.models import (
    CheckoutSession,
    CheckoutStateEvent,
    InventoryReservation,
)
from app.domains.checkout.schemas import (
    CheckoutCancelRequest,
    CheckoutConfirmRequest,
    CheckoutCreateRequest,
    CheckoutSessionResponse,
    CheckoutStateEventItem,
    CheckoutValidateRequest,
    CheckoutValidationResponse,
    MerchantFulfillmentGroupRead,
    ReservationSummary,
    SandboxPaymentSummary,
    SandboxWebhookRequest,
    SandboxWebhookResponse,
)
from app.domains.merchants.models import Merchant
from app.domains.operations.models import AuditLog
from app.domains.orders.models import (
    MerchantFulfillmentGroup,
    Order,
    OrderItem,
    OrderStatusHistory,
)
from app.domains.payments.models import Payment, PaymentTransaction, PaymentWebhook
from app.modules.guardrail_cart_ledger.checkout_validator import CheckoutValidationEngine
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    ZERO,
    allocate_amount_proportionally,
    quantize_inr,
)
from app.modules.payment_settlement.sandbox_adapter import LocalSandboxPaymentAdapter

ALLOWED_CHECKOUT_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"VALIDATED", "FAILED", "CANCELLED"},
    "VALIDATED": {"AWAITING_CONFIRMATION", "FAILED", "CANCELLED", "EXPIRED"},
    "AWAITING_CONFIRMATION": {"CONFIRMED", "FAILED", "CANCELLED", "EXPIRED"},
    "CONFIRMED": {"PAYMENT_PENDING", "FAILED", "CANCELLED"},
    "PAYMENT_PENDING": {"PAID", "FAILED", "CANCELLED", "EXPIRED"},
    "PAID": set(),
    "FAILED": set(),
    "CANCELLED": set(),
    "EXPIRED": set(),
}


class CheckoutExecutionService:
    """Deterministic commerce execution service owning checkout state, reservations, and orders."""

    def __init__(
        self,
        *,
        settings: Settings,
        validator: CheckoutValidationEngine,
        payment_adapter: LocalSandboxPaymentAdapter,
    ) -> None:
        self._settings = settings
        self._validator = validator
        self._payment_adapter = payment_adapter

    @property
    def payment_adapter(self) -> LocalSandboxPaymentAdapter:
        return self._payment_adapter

    def _transition(
        self,
        session: AsyncSession,
        checkout: CheckoutSession,
        to_status: str,
        *,
        actor_type: str,
        actor_id: str | None = None,
        idempotency_key: str | None = None,
        reason: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        current = checkout.status
        allowed = ALLOWED_CHECKOUT_TRANSITIONS.get(current, set())
        if to_status not in allowed:
            raise ConflictError(
                f"Invalid checkout transition from '{current}' to '{to_status}'.",
                details={"from_status": current, "to_status": to_status},
            )
        checkout.status = to_status
        session.add(
            CheckoutStateEvent(
                checkout_session_id=checkout.id,
                from_status=current,
                to_status=to_status,
                actor_type=actor_type,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
                reason=reason,
                metadata_json=metadata or {},
            )
        )

    async def _release_reservations(
        self,
        session: AsyncSession,
        checkout: CheckoutSession,
        *,
        target_status: str = "RELEASED",
    ) -> None:
        res_stmt = (
            select(InventoryReservation)
            .where(
                InventoryReservation.checkout_session_id == checkout.id,
                InventoryReservation.status == "ACTIVE",
            )
            .with_for_update()
        )
        active_holds = list((await session.execute(res_stmt)).scalars().all())
        if not active_holds:
            return

        inv_ids = sorted({h.inventory_id for h in active_holds})
        inv_stmt = (
            select(Inventory)
            .where(Inventory.id.in_(inv_ids))
            .order_by(Inventory.id.asc())
            .with_for_update()
        )
        inv_map = {inv.id: inv for inv in (await session.execute(inv_stmt)).scalars().all()}
        now = utc_now()
        for hold in active_holds:
            inv = inv_map.get(hold.inventory_id)
            if inv is not None:
                inv.reserved_quantity = max(inv.reserved_quantity - hold.quantity, 0)
            hold.status = target_status
            hold.released_at = now

    async def _commit_reservations(
        self,
        session: AsyncSession,
        checkout: CheckoutSession,
    ) -> None:
        res_stmt = (
            select(InventoryReservation)
            .where(
                InventoryReservation.checkout_session_id == checkout.id,
                InventoryReservation.status == "ACTIVE",
            )
            .with_for_update()
        )
        active_holds = list((await session.execute(res_stmt)).scalars().all())
        if not active_holds:
            return

        inv_ids = sorted({h.inventory_id for h in active_holds})
        inv_stmt = (
            select(Inventory)
            .where(Inventory.id.in_(inv_ids))
            .order_by(Inventory.id.asc())
            .with_for_update()
        )
        inv_map = {inv.id: inv for inv in (await session.execute(inv_stmt)).scalars().all()}
        now = utc_now()
        for hold in active_holds:
            inv = inv_map.get(hold.inventory_id)
            if inv is not None:
                inv.stock_quantity = max(inv.stock_quantity - hold.quantity, 0)
                inv.reserved_quantity = max(inv.reserved_quantity - hold.quantity, 0)
            hold.status = "COMMITTED"
            hold.released_at = now

    async def _load_checkout(
        self, session: AsyncSession, checkout_id: uuid.UUID, *, lock: bool = False
    ) -> CheckoutSession:
        stmt = (
            select(CheckoutSession)
            .where(CheckoutSession.id == checkout_id)
            .options(
                selectinload(CheckoutSession.reservations),
                selectinload(CheckoutSession.state_events),
            )
        )
        if lock:
            stmt = stmt.with_for_update()
        checkout = (await session.execute(stmt)).scalar_one_or_none()
        if checkout is None:
            raise NotFoundError(f"Checkout session '{checkout_id}' was not found.")
        return checkout

    async def _serialize_checkout(
        self, session: AsyncSession, checkout: CheckoutSession
    ) -> CheckoutSessionResponse:
        order_number: str | None = None
        fulfillment_reads: list[MerchantFulfillmentGroupRead] = []
        if checkout.order_id is not None:
            order_obj = await session.get(Order, checkout.order_id)
            if order_obj is not None:
                order_number = order_obj.order_number
            fg_rows = list(
                (
                    await session.execute(
                        select(MerchantFulfillmentGroup)
                        .where(MerchantFulfillmentGroup.order_id == checkout.order_id)
                        .order_by(MerchantFulfillmentGroup.fulfillment_number.asc())
                    )
                )
                .scalars()
                .all()
            )
            if fg_rows:
                m_rows = (
                    (
                        await session.execute(
                            select(Merchant).where(
                                Merchant.id.in_([fg.merchant_id for fg in fg_rows])
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                m_names = {m.id: m.name for m in m_rows}
                for fg in fg_rows:
                    fg_dto = MerchantFulfillmentGroupRead.model_validate(fg)
                    fg_dto.merchant_name = m_names.get(fg.merchant_id)
                    fulfillment_reads.append(fg_dto)

        sandbox_payment: SandboxPaymentSummary | None = None
        if checkout.payment_reference:
            pay = (
                await session.execute(
                    select(Payment).where(
                        Payment.transaction_reference == checkout.payment_reference
                    )
                )
            ).scalar_one_or_none()
            if pay is not None:
                sandbox_payment = SandboxPaymentSummary(
                    payment_id=pay.id,
                    payment_reference=pay.transaction_reference or checkout.payment_reference,
                    provider=pay.provider,
                    payment_method=pay.payment_method,
                    status=pay.status,
                    amount_inr=pay.amount,
                    currency=pay.currency,
                    upi_vpa_masked=pay.upi_vpa_masked,
                    order_id=pay.order_id,
                    order_number=order_number,
                    checkout_session_id=checkout.id,
                    checkout_status=checkout.status,
                    captured_at=pay.captured_at,
                    failure_reason=pay.failure_reason,
                )

        now = utc_now()
        is_expired = checkout.status == "EXPIRED" or (
            checkout.status in {"DRAFT", "VALIDATED", "AWAITING_CONFIRMATION"}
            and checkout.expires_at <= now
        )
        events = sorted(checkout.state_events, key=lambda e: e.created_at)

        return CheckoutSessionResponse(
            checkout_id=checkout.id,
            checkout_number=checkout.checkout_number,
            user_id=checkout.user_id,
            cart_id=checkout.cart_id,
            cart_version=checkout.cart_version,
            status=checkout.status,
            currency=checkout.currency,
            subtotal_amount=checkout.subtotal_amount,
            discount_amount=checkout.discount_amount,
            gst_amount=checkout.gst_amount,
            delivery_charge=checkout.delivery_charge,
            total_amount=checkout.total_amount,
            coupon_code=checkout.coupon_code,
            snapshot=checkout.snapshot_json,
            validation_warnings=checkout.validation_warnings_json,
            expires_at=checkout.expires_at,
            is_expired=is_expired,
            confirmed_at=checkout.confirmed_at,
            paid_at=checkout.paid_at,
            cancelled_at=checkout.cancelled_at,
            order_id=checkout.order_id,
            order_number=order_number,
            payment_reference=checkout.payment_reference,
            payment_status=checkout.payment_status,
            failure_reason=checkout.failure_reason,
            sandbox_payment=sandbox_payment,
            reservations=[ReservationSummary.model_validate(r) for r in checkout.reservations],
            fulfillment_groups=fulfillment_reads,
            state_events=[CheckoutStateEventItem.model_validate(e) for e in events],
            created_at=checkout.created_at,
            updated_at=checkout.updated_at,
        )

    async def validate_checkout(
        self, session: AsyncSession, payload: CheckoutValidateRequest
    ) -> CheckoutValidationResponse:
        return await self._validator.validate(
            session,
            user_id=payload.user_id,
            cart_id=payload.cart_id,
            coupon_code=payload.coupon_code,
            coupon_codes=payload.coupon_codes,
            auto_optimize_coupons=payload.auto_optimize_coupons,
            strict_price_lock=payload.strict_price_lock,
            shipping_address_id=payload.shipping_address_id,
            lock_for_checkout=False,
        )

    async def create_checkout_session(
        self, session: AsyncSession, payload: CheckoutCreateRequest
    ) -> CheckoutSessionResponse:
        # Idempotent replay check
        existing = (
            await session.execute(
                select(CheckoutSession)
                .where(CheckoutSession.idempotency_key == payload.idempotency_key)
                .options(
                    selectinload(CheckoutSession.reservations),
                    selectinload(CheckoutSession.state_events),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.user_id != payload.user_id:
                raise ConflictError(
                    "Idempotency key already used by another user.",
                    details={"idempotency_key": payload.idempotency_key},
                )
            return await self._serialize_checkout(session, existing)

        validation = await self._validator.validate(
            session,
            user_id=payload.user_id,
            cart_id=payload.cart_id,
            coupon_code=payload.coupon_code,
            coupon_codes=payload.coupon_codes,
            auto_optimize_coupons=payload.auto_optimize_coupons,
            strict_price_lock=payload.strict_price_lock,
            shipping_address_id=payload.shipping_address_id,
            lock_for_checkout=True,
        )
        if not validation.valid:
            raise AppError(
                "Checkout validation failed. Resolve cart errors before proceeding.",
                error_code="CHECKOUT_VALIDATION_FAILED",
                status_code=422,
                details={
                    "errors": [e.model_dump(mode="json") for e in validation.errors],
                    "warnings": [w.model_dump(mode="json") for w in validation.warnings],
                },
            )

        now = utc_now()
        ttl_secs = payload.snapshot_ttl_seconds or self._settings.checkout_snapshot_ttl_seconds
        expires_at = now + timedelta(seconds=ttl_secs)

        # Immutable snapshot capturing locked prices, GST breakup, delivery, coupons, and address
        applied_coupons_snap = (
            [c.model_dump(mode="json") for c in validation.coupon_optimization.selected_coupons]
            if validation.coupon_optimization is not None
            else []
        )
        snapshot_dict = {
            "currency": validation.totals.currency,
            "shipping_address": validation.shipping_address_snapshot,
            "merchant_groups": [g.model_dump(mode="json") for g in validation.merchant_groups],
            "totals": validation.totals.model_dump(mode="json"),
            "applied_coupons": applied_coupons_snap,
            "strict_price_lock": payload.strict_price_lock,
            "captured_at": now.isoformat(),
        }

        checkout = CheckoutSession(
            checkout_number=f"CHK-{uuid.uuid4().hex[:10].upper()}",
            user_id=payload.user_id,
            cart_id=validation.cart_id,
            cart_version=validation.cart_version,
            shipping_address_id=payload.shipping_address_id,
            status="DRAFT",
            currency=validation.totals.currency,
            subtotal_amount=validation.totals.subtotal_inr,
            discount_amount=validation.totals.discount_inr,
            gst_amount=validation.totals.gst_amount_inr,
            delivery_charge=validation.totals.delivery_charge_inr,
            total_amount=validation.totals.payable_total_inr,
            coupon_code=validation.totals.applied_coupon_code,
            snapshot_json=snapshot_dict,
            validation_warnings_json=[w.model_dump(mode="json") for w in validation.warnings],
            idempotency_key=payload.idempotency_key,
            expires_at=expires_at,
        )
        session.add(checkout)
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise ConflictError("Duplicate checkout idempotency key.") from exc

        # Record DRAFT -> VALIDATED -> AWAITING_CONFIRMATION transitions
        session.add(
            CheckoutStateEvent(
                checkout_session_id=checkout.id,
                from_status=None,
                to_status="DRAFT",
                actor_type="SYSTEM",
                actor_id=str(payload.user_id),
                idempotency_key=payload.idempotency_key,
                reason="Checkout session initialized from active universal cart",
            )
        )
        self._transition(
            session,
            checkout,
            "VALIDATED",
            actor_type="SYSTEM",
            actor_id=str(payload.user_id),
            idempotency_key=payload.idempotency_key,
            reason="Live PostgreSQL prices, inventory, GST, and delivery validated",
        )

        # Create time-bounded inventory reservations (inventory rows are already row-locked!)
        all_items = [item for grp in validation.merchant_groups for item in grp.items]
        inv_pairs = [(i.product_variant_id, i.merchant_id) for i in all_items]
        inv_rows = (
            (
                await session.execute(
                    select(Inventory)
                    .where(
                        Inventory.product_variant_id.in_([p[0] for p in inv_pairs]),
                        Inventory.merchant_id.in_([p[1] for p in inv_pairs]),
                    )
                    .order_by(Inventory.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        inv_map = {(inv.product_variant_id, inv.merchant_id): inv for inv in inv_rows}

        for item in all_items:
            inv = inv_map.get((item.product_variant_id, item.merchant_id))
            if inv is None or item.quantity > inv.available_quantity:
                await session.rollback()
                raise AppError(
                    f"Concurrent inventory depletion for SKU '{item.sku}'.",
                    error_code="INSUFFICIENT_STOCK",
                    status_code=409,
                )
            inv.reserved_quantity += item.quantity
            session.add(
                InventoryReservation(
                    checkout_session_id=checkout.id,
                    inventory_id=inv.id,
                    product_variant_id=item.product_variant_id,
                    merchant_id=item.merchant_id,
                    quantity=item.quantity,
                    status="ACTIVE",
                    expires_at=expires_at,
                )
            )

        self._transition(
            session,
            checkout,
            "AWAITING_CONFIRMATION",
            actor_type="SYSTEM",
            actor_id=str(payload.user_id),
            idempotency_key=payload.idempotency_key,
            reason="Inventory reserved and immutable snapshot locked; awaiting user confirmation",
        )
        session.add(
            AuditLog(
                actor_type="USER",
                actor_id=str(payload.user_id),
                action="CHECKOUT_SESSION_CREATED",
                resource_type="checkout_session",
                resource_id=str(checkout.id),
                metadata_json={
                    "checkout_number": checkout.checkout_number,
                    "payable_total_inr": str(checkout.total_amount),
                    "cart_version": checkout.cart_version,
                },
            )
        )

        await session.commit()
        refreshed = await self._load_checkout(session, checkout.id)
        return await self._serialize_checkout(session, refreshed)

    async def get_checkout_session(
        self,
        session: AsyncSession,
        checkout_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
    ) -> CheckoutSessionResponse:
        checkout = await self._load_checkout(session, checkout_id)
        if user_id is not None and checkout.user_id != user_id:
            raise AppError(
                "You are not authorized to access this checkout session.",
                error_code="CHECKOUT_OWNERSHIP_DENIED",
                status_code=403,
            )
        return await self._serialize_checkout(session, checkout)

    async def confirm_checkout(
        self,
        session: AsyncSession,
        checkout_id: uuid.UUID,
        payload: CheckoutConfirmRequest,
    ) -> CheckoutSessionResponse:
        # HARD GUARDRAIL: Explicit human user confirmation required; block LLM/agent bypass
        if not payload.explicit_user_confirmation or payload.confirmation_actor != "USER":
            session.add(
                AuditLog(
                    actor_type="AGENT"
                    if payload.confirmation_actor in {"AGENT", "LLM"}
                    else "SYSTEM",
                    actor_id=str(payload.user_id),
                    action="CHECKOUT_CONFIRMATION_BLOCKED",
                    resource_type="checkout_session",
                    resource_id=str(checkout_id),
                    metadata_json={
                        "explicit_user_confirmation": payload.explicit_user_confirmation,
                        "confirmation_actor": payload.confirmation_actor,
                    },
                )
            )
            await session.commit()
            raise GuardrailViolationError(
                "Explicit shopper confirmation (explicit_user_confirmation=true, "
                "confirmation_actor='USER') is required before initiating payment. "
                "AI agents and LLMs cannot authorize checkout or payments."
            )

        checkout = await self._load_checkout(session, checkout_id, lock=True)
        if checkout.user_id != payload.user_id:
            raise NotFoundError(f"Checkout session '{checkout_id}' was not found for this user.")

        # Idempotent replay on confirm_idempotency_key
        if checkout.confirm_idempotency_key == payload.idempotency_key:
            return await self._serialize_checkout(session, checkout)

        # Also check if confirm_idempotency_key was used on a different checkout
        other_confirm = (
            await session.execute(
                select(CheckoutSession).where(
                    CheckoutSession.confirm_idempotency_key == payload.idempotency_key,
                    CheckoutSession.id != checkout.id,
                )
            )
        ).scalar_one_or_none()
        if other_confirm is not None:
            raise ConflictError(
                "This confirmation idempotency key was already used for another checkout."
            )

        now = utc_now()
        if checkout.status == "AWAITING_CONFIRMATION" and checkout.expires_at <= now:
            await self._release_reservations(session, checkout, target_status="EXPIRED")
            self._transition(
                session,
                checkout,
                "EXPIRED",
                actor_type="SYSTEM",
                reason="Checkout snapshot expired prior to confirmation",
            )
            await session.commit()
            raise ConflictError(
                "Checkout snapshot has expired. Please create a new checkout session.",
                details={
                    "checkout_id": str(checkout.id),
                    "expired_at": checkout.expires_at.isoformat(),
                },
            )

        if checkout.status != "AWAITING_CONFIRMATION":
            raise ConflictError(
                f"Checkout session is in status '{checkout.status}' and cannot be confirmed.",
                details={"status": checkout.status},
            )

        # Reject confirmation if cart version changed after snapshot creation
        cart = await session.get(Cart, checkout.cart_id)
        if cart is None or cart.version != checkout.cart_version:
            raise ConflictError(
                "Cart contents changed after this checkout snapshot was generated. "
                "Please revalidate and create a fresh checkout session.",
                details={
                    "snapshot_cart_version": checkout.cart_version,
                    "current_cart_version": cart.version if cart else None,
                },
            )

        # Row-locked coupon revalidation before initiating payment (prevents concurrent overuse)
        snap = dict(checkout.snapshot_json or {})
        applied_coupons_snap: list[dict[str, Any]] = list(snap.get("applied_coupons") or [])
        coupon_codes_to_lock = sorted(
            {
                str(c["code"]).upper()
                for c in applied_coupons_snap
                if isinstance(c, dict) and c.get("code")
            }
        )
        if not coupon_codes_to_lock and checkout.coupon_code:
            coupon_codes_to_lock = [checkout.coupon_code.upper()]

        if coupon_codes_to_lock:
            locked_coupons = list(
                (
                    await session.execute(
                        select(Coupon)
                        .where(Coupon.code.in_(coupon_codes_to_lock))
                        .order_by(Coupon.id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            by_code = {c.code.upper(): c for c in locked_coupons}
            for code_u in coupon_codes_to_lock:
                c_row = by_code.get(code_u)
                if c_row is None or not c_row.is_active:
                    raise ConflictError(
                        f"Coupon '{code_u}' is no longer active.",
                        details={"coupon_code": code_u, "error_code": "COUPON_INACTIVE"},
                    )
                if c_row.valid_until is not None and c_row.valid_until < now:
                    raise ConflictError(
                        f"Coupon '{code_u}' expired before checkout confirmation.",
                        details={"coupon_code": code_u, "error_code": "COUPON_EXPIRED"},
                    )
                if c_row.usage_limit is not None and c_row.used_count >= c_row.usage_limit:
                    raise ConflictError(
                        f"Coupon '{code_u}' global redemption limit was reached.",
                        details={"coupon_code": code_u, "error_code": "COUPON_EXHAUSTED"},
                    )
                if c_row.per_user_limit is not None:
                    used_by_user = int(
                        (
                            await session.execute(
                                select(func.count(CouponRedemption.id)).where(
                                    CouponRedemption.coupon_id == c_row.id,
                                    CouponRedemption.user_id == payload.user_id,
                                )
                            )
                        ).scalar_one()
                    )
                    if used_by_user >= c_row.per_user_limit:
                        raise ConflictError(
                            f"Per-user redemption limit reached for coupon '{code_u}'.",
                            details={
                                "coupon_code": code_u,
                                "error_code": "COUPON_USER_LIMIT_REACHED",
                            },
                        )
            # Reserve coupon slot atomically inside the FOR UPDATE transaction to prevent races
            for code_u in coupon_codes_to_lock:
                c_row = by_code.get(code_u)
                if c_row is not None:
                    c_row.used_count += 1
            snap["coupons_reserved"] = True
            checkout.snapshot_json = snap

        if payload.simulate_failed_merchant_id is not None:
            snap["simulate_failed_merchant_id"] = str(payload.simulate_failed_merchant_id)
            checkout.snapshot_json = snap

        checkout.confirm_idempotency_key = payload.idempotency_key
        checkout.confirmation_actor = "USER"
        checkout.confirmed_at = now

        self._transition(
            session,
            checkout,
            "CONFIRMED",
            actor_type="USER",
            actor_id=str(payload.user_id),
            idempotency_key=payload.idempotency_key,
            reason="Shopper explicitly confirmed immutable checkout snapshot",
        )

        # Initiate Local Sandbox payment attempt ONLY after explicit confirmation
        pay_result = await self._payment_adapter.create_payment_attempt(
            session,
            checkout_session_id=checkout.id,
            user_id=payload.user_id,
            amount_inr=checkout.total_amount,
            payment_method=payload.payment_method,
            idempotency_key=f"pay_{payload.idempotency_key}",
            upi_vpa_masked=payload.upi_vpa_masked,
        )
        checkout.payment_reference = pay_result.payment.transaction_reference
        checkout.payment_status = pay_result.payment.status

        self._transition(
            session,
            checkout,
            "PAYMENT_PENDING",
            actor_type="SYSTEM",
            actor_id=str(payload.user_id),
            idempotency_key=payload.idempotency_key,
            reason="Local sandbox payment attempt initiated",
            metadata={"payment_reference": checkout.payment_reference, "sandbox": True},
        )
        await session.commit()

        # Simulate immediate webhook delivery for SUCCESS or FAILED outcomes
        if payload.simulated_outcome in {"SUCCESS", "FAILED"}:
            event_type = (
                "payment.captured" if payload.simulated_outcome == "SUCCESS" else "payment.failed"
            )
            event_id = f"sbx_evt_{payload.idempotency_key}"
            payment_ref = checkout.payment_reference or ""
            sig = self._payment_adapter.compute_webhook_signature(event_id, payment_ref, event_type)
            await self.process_sandbox_webhook(
                session,
                SandboxWebhookRequest(
                    event_id=event_id,
                    event_type=event_type,
                    payment_reference=payment_ref,
                    failure_reason=(
                        "Simulated sandbox payment declined"
                        if payload.simulated_outcome == "FAILED"
                        else None
                    ),
                    signature=sig,
                ),
            )

        final_checkout = await self._load_checkout(session, checkout.id)
        return await self._serialize_checkout(session, final_checkout)

    async def cancel_checkout(
        self,
        session: AsyncSession,
        checkout_id: uuid.UUID,
        payload: CheckoutCancelRequest,
    ) -> CheckoutSessionResponse:
        checkout = await self._load_checkout(session, checkout_id, lock=True)
        if checkout.user_id != payload.user_id:
            raise NotFoundError(f"Checkout session '{checkout_id}' was not found for this user.")

        if checkout.status == "CANCELLED":
            return await self._serialize_checkout(session, checkout)

        if checkout.status == "PAID":
            raise ConflictError(
                "Paid checkout cannot be cancelled here. Use order cancellation/returns workflow."
            )

        await self._release_reservations(session, checkout, target_status="RELEASED")
        checkout.cancelled_at = utc_now()
        checkout.failure_reason = payload.reason
        self._transition(
            session,
            checkout,
            "CANCELLED",
            actor_type="USER",
            actor_id=str(payload.user_id),
            idempotency_key=payload.idempotency_key,
            reason=payload.reason,
        )
        session.add(
            AuditLog(
                actor_type="USER",
                actor_id=str(payload.user_id),
                action="CHECKOUT_CANCELLED",
                resource_type="checkout_session",
                resource_id=str(checkout.id),
                metadata_json={"reason": payload.reason},
            )
        )
        await session.commit()
        refreshed = await self._load_checkout(session, checkout.id)
        return await self._serialize_checkout(session, refreshed)

    async def process_sandbox_webhook(
        self,
        session: AsyncSession,
        payload: SandboxWebhookRequest,
    ) -> SandboxWebhookResponse:
        # 1. Deduplicate by unique event_id first
        existing_wh = (
            await session.execute(
                select(PaymentWebhook).where(PaymentWebhook.event_id == payload.event_id)
            )
        ).scalar_one_or_none()
        if existing_wh is not None:
            pay = (
                await session.get(Payment, existing_wh.payment_id)
                if existing_wh.payment_id
                else None
            )
            checkout_obj = (
                await session.get(CheckoutSession, pay.checkout_session_id)
                if pay and pay.checkout_session_id
                else None
            )
            order_obj = (
                await session.get(Order, checkout_obj.order_id)
                if checkout_obj and checkout_obj.order_id
                else None
            )
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                duplicate_event=True,
                payment_reference=payload.payment_reference,
                payment_status=pay.status if pay else "UNKNOWN",
                checkout_id=checkout_obj.id if checkout_obj else None,
                checkout_status=checkout_obj.status if checkout_obj else None,
                order_id=order_obj.id if order_obj else None,
                order_number=order_obj.order_number if order_obj else None,
                message="Duplicate webhook event ignored idempotently; no duplicate order created.",
            )

        # 2. Look up Payment and row-lock CheckoutSession
        pay = (
            await session.execute(
                select(Payment)
                .where(Payment.transaction_reference == payload.payment_reference)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if pay is None:
            raise NotFoundError(
                f"Sandbox payment with reference '{payload.payment_reference}' was not found."
            )

        sig_valid = (
            self._payment_adapter.verify_webhook_signature(
                event_id=payload.event_id,
                payment_reference=payload.payment_reference,
                event_type=payload.event_type,
                signature=payload.signature,
            )
            if payload.signature
            else True
        )

        webhook = PaymentWebhook(
            provider="DEMO",
            event_id=payload.event_id,
            event_type=payload.event_type,
            payment_id=pay.id,
            razorpay_order_id=pay.razorpay_order_id,
            processing_status="PROCESSING",
            signature_verified=sig_valid,
            payload=payload.model_dump(mode="json"),
        )
        session.add(webhook)
        await session.flush()

        if pay.checkout_session_id is None:
            webhook.processing_status = "IGNORED"
            webhook.processed_at = utc_now()
            await session.commit()
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                payment_reference=payload.payment_reference,
                payment_status=pay.status,
                message="Payment is not linked to a checkout session.",
            )

        checkout = await self._load_checkout(session, pay.checkout_session_id, lock=True)
        now = utc_now()

        if payload.event_type == "payment.pending":
            webhook.processing_status = "PROCESSED"
            webhook.processed_at = now
            await session.commit()
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="PROCESSED",
                payment_reference=payload.payment_reference,
                payment_status=pay.status,
                checkout_id=checkout.id,
                checkout_status=checkout.status,
                message="Sandbox payment remains pending.",
            )

        if payload.event_type == "payment.failed":
            if checkout.status == "PAID":
                webhook.processing_status = "IGNORED"
                webhook.processed_at = now
                await session.commit()
                return SandboxWebhookResponse(
                    event_id=payload.event_id,
                    event_type=payload.event_type,
                    processing_status="IGNORED",
                    duplicate_event=True,
                    payment_reference=payload.payment_reference,
                    payment_status=pay.status,
                    checkout_id=checkout.id,
                    checkout_status=checkout.status,
                    order_id=checkout.order_id,
                    message="Checkout already PAID; late failure event ignored.",
                )

            reason = payload.failure_reason or "Simulated sandbox payment failure"
            pay.status = "FAILED"
            pay.failure_code = "SANDBOX_DECLINED"
            pay.failure_reason = reason
            checkout.payment_status = "FAILED"
            checkout.failure_reason = reason

            if checkout.status == "PAYMENT_PENDING":
                await self._release_reservations(session, checkout, target_status="RELEASED")
                # Release any coupon slots reserved at confirmation time
                fail_snap = dict(checkout.snapshot_json or {})
                if fail_snap.get("coupons_reserved"):
                    res_codes = sorted(
                        {
                            str(c["code"]).upper()
                            for c in (fail_snap.get("applied_coupons") or [])
                            if isinstance(c, dict) and c.get("code")
                        }
                    )
                    if not res_codes and checkout.coupon_code:
                        res_codes = [checkout.coupon_code.upper()]
                    if res_codes:
                        locked_c = (
                            (
                                await session.execute(
                                    select(Coupon)
                                    .where(Coupon.code.in_(res_codes))
                                    .order_by(Coupon.id.asc())
                                    .with_for_update()
                                )
                            )
                            .scalars()
                            .all()
                        )
                        for c_row in locked_c:
                            c_row.used_count = max(c_row.used_count - 1, 0)
                    fail_snap["coupons_reserved"] = False
                    checkout.snapshot_json = fail_snap
                self._transition(
                    session,
                    checkout,
                    "FAILED",
                    actor_type="PAYMENT_WEBHOOK",
                    actor_id=payload.event_id,
                    reason=reason,
                )

            session.add(
                PaymentTransaction(
                    payment_id=pay.id,
                    transaction_type="VOID",
                    transaction_reference=f"SBX-FAIL-{uuid.uuid4().hex[:10].upper()}",
                    idempotency_key=f"fail_{payload.event_id}",
                    amount=pay.amount,
                    currency=pay.currency,
                    status="FAILED",
                    error_message=reason,
                )
            )
            webhook.processing_status = "PROCESSED"
            webhook.processed_at = now
            await session.commit()
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="PROCESSED",
                payment_reference=payload.payment_reference,
                payment_status=pay.status,
                checkout_id=checkout.id,
                checkout_status=checkout.status,
                message=(
                    "Sandbox payment failed; inventory reservations released and no order created."
                ),
            )

        # event_type == "payment.captured" -> Create EXACTLY ONE Order from immutable snapshot
        if checkout.order_id is not None or checkout.status == "PAID":
            existing_order = (
                await session.get(Order, checkout.order_id) if checkout.order_id else None
            )
            webhook.processing_status = "IGNORED"
            webhook.processed_at = now
            await session.commit()
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                duplicate_event=True,
                payment_reference=payload.payment_reference,
                payment_status=pay.status,
                checkout_id=checkout.id,
                checkout_status=checkout.status,
                order_id=existing_order.id if existing_order else None,
                order_number=existing_order.order_number if existing_order else None,
                message="Order already created for this checkout; webhook replay safely ignored.",
            )

        if checkout.status != "PAYMENT_PENDING":
            webhook.processing_status = "IGNORED"
            webhook.processed_at = now
            await session.commit()
            return SandboxWebhookResponse(
                event_id=payload.event_id,
                event_type=payload.event_type,
                processing_status="IGNORED",
                payment_reference=payload.payment_reference,
                payment_status=pay.status,
                checkout_id=checkout.id,
                checkout_status=checkout.status,
                message=f"Checkout is in status '{checkout.status}'; capture event ignored.",
            )

        # Build Order strictly from immutable checkout.snapshot_json
        snapshot = checkout.snapshot_json or {}
        order = Order(
            order_number=f"ORD-{uuid.uuid4().hex[:10].upper()}",
            user_id=checkout.user_id,
            cart_id=checkout.cart_id,
            shipping_address_id=checkout.shipping_address_id,
            shipping_address_snapshot=snapshot.get("shipping_address") or {},
            status="CONFIRMED",
            currency=checkout.currency,
            subtotal_amount=checkout.subtotal_amount,
            discount_amount=checkout.discount_amount,
            gst_amount=checkout.gst_amount,
            delivery_charge=checkout.delivery_charge,
            total_amount=checkout.total_amount,
            idempotency_key=f"chk_order_{checkout.id}",
            notes=(
                f"Created from deterministic checkout {checkout.checkout_number} (sandbox payment)"
            ),
        )
        session.add(order)
        await session.flush()

        sim_failed_merchant_raw = snapshot.get("simulate_failed_merchant_id")
        sim_failed_merchant_id = (
            uuid.UUID(str(sim_failed_merchant_raw)) if sim_failed_merchant_raw else None
        )

        created_items_by_merchant: dict[uuid.UUID, list[OrderItem]] = {}
        for grp in snapshot.get("merchant_groups", []):
            grp_merchant_id = uuid.UUID(grp["merchant_id"])
            grp_discount = quantize_inr(Decimal(str(grp.get("discount_inr", "0.00"))))
            grp_items = grp.get("items", [])
            item_weights = [Decimal(str(it["line_total_inr"])) for it in grp_items]
            per_item_discounts = allocate_amount_proportionally(grp_discount, item_weights)
            is_failed_merchant = (
                sim_failed_merchant_id is not None and grp_merchant_id == sim_failed_merchant_id
            )
            mfg_code = (
                f"MFG-{order.order_number[-6:]}-{str(grp.get('merchant_code', 'M'))[:8].upper()}"
            )

            for item, item_disc in zip(grp_items, per_item_discounts, strict=True):
                oi = OrderItem(
                    order_id=order.id,
                    merchant_id=uuid.UUID(item["merchant_id"]),
                    product_id=uuid.UUID(item["product_id"]),
                    product_variant_id=uuid.UUID(item["product_variant_id"]),
                    merchant_external_order_id=mfg_code,
                    product_name_snapshot=item["product_name"],
                    sku_snapshot=item["sku"],
                    quantity=int(item["quantity"]),
                    unit_price=Decimal(str(item["live_unit_price_inr"])),
                    gst_rate_pct=Decimal(str(item["gst_rate_pct"])),
                    gst_amount=Decimal(str(item["gst_amount_inr"])),
                    discount_amount=item_disc,
                    line_total=Decimal(str(item["line_total_inr"])),
                    currency=item.get("currency", "INR"),
                    item_status="CANCELLED" if is_failed_merchant else "CONFIRMED",
                )
                session.add(oi)
                created_items_by_merchant.setdefault(grp_merchant_id, []).append(oi)

        session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=None,
                to_status="CREATED",
                changed_by_type="SYSTEM",
                reason=f"Order created from checkout {checkout.checkout_number}",
            )
        )
        session.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status="CREATED",
                to_status="CONFIRMED",
                changed_by_type="SYSTEM",
                reason=f"Local sandbox payment captured ({payload.payment_reference})",
            )
        )
        await session.flush()

        # Initialize per-merchant simulated shipments, ORDER_CONFIRMED tracking event & notification
        from app.modules.post_purchase.service import PostPurchaseService

        shipments = await PostPurchaseService().initialize_order_post_purchase(
            session,
            order,
            reference_id=payload.payment_reference,
        )
        shipment_by_merchant = {s.merchant_id: s for s in shipments}

        # Create explicit child MerchantFulfillmentGroup records (1 per merchant)
        failed_merchant_count = 0
        total_merchant_count = len(snapshot.get("merchant_groups", []))
        for idx, grp in enumerate(snapshot.get("merchant_groups", []), start=1):
            grp_merchant_id = uuid.UUID(grp["merchant_id"])
            ship_obj = shipment_by_merchant.get(grp_merchant_id)
            is_failed_merchant = (
                sim_failed_merchant_id is not None and grp_merchant_id == sim_failed_merchant_id
            )
            if is_failed_merchant:
                failed_merchant_count += 1
                if ship_obj is not None:
                    ship_obj.status = "FAILED"

            grp_sub = quantize_inr(Decimal(str(grp.get("subtotal_inr", "0.00"))))
            grp_disc = quantize_inr(Decimal(str(grp.get("discount_inr", "0.00"))))
            grp_gst = quantize_inr(Decimal(str(grp.get("gst_amount_inr", "0.00"))))
            grp_ship = quantize_inr(Decimal(str(grp.get("delivery_charge_inr", "0.00"))))
            grp_pay = quantize_inr(
                Decimal(str(grp.get("payable_inr", str(max(grp_sub - grp_disc + grp_ship, ZERO)))))
            )
            grp_plat = quantize_inr(Decimal(str(grp.get("platform_funded_discount_inr", "0.00"))))
            grp_merch = quantize_inr(Decimal(str(grp.get("merchant_funded_discount_inr", "0.00"))))
            fg = MerchantFulfillmentGroup(
                fulfillment_number=f"MFG-{order.order_number[-8:]}-{idx:02d}",
                order_id=order.id,
                merchant_id=grp_merchant_id,
                shipment_id=ship_obj.id if ship_obj is not None else None,
                status="FAILED" if is_failed_merchant else "CONFIRMED",
                currency=checkout.currency,
                subtotal_amount=grp_sub,
                discount_amount=grp_disc,
                gst_amount=grp_gst,
                shipping_amount=grp_ship,
                payable_amount=grp_pay,
                platform_funded_discount=grp_plat,
                merchant_funded_discount=grp_merch,
                estimated_delivery_label=str(
                    grp.get("estimated_delivery_days") or "Estimated 2–4 business days"
                ),
                return_window_days=int(grp.get("return_window_days", 7)),
                failure_reason=(
                    "Simulated merchant fulfillment acceptance failure; eligible for partial refund"
                    if is_failed_merchant
                    else None
                ),
                metadata_json={
                    "merchant_code": grp.get("merchant_code"),
                    "merchant_name": grp.get("merchant_name"),
                    "applied_coupon_codes": grp.get("applied_coupon_codes", []),
                },
            )
            session.add(fg)

        if failed_merchant_count > 0:
            if failed_merchant_count == total_merchant_count:
                order.status = "CANCELLED"
                order.cancelled_at = now
            else:
                order.status = "PROCESSING"
            session.add(
                OrderStatusHistory(
                    order_id=order.id,
                    from_status="CONFIRMED",
                    to_status=order.status,
                    changed_by_type="SYSTEM",
                    reason=(
                        f"{failed_merchant_count}/{total_merchant_count} merchant fulfillment "
                        "group(s) failed acceptance; healthy merchant groups remain active."
                    ),
                )
            )

        # Commit inventory reservations (deduct stock_quantity and release reserved_quantity)
        await self._commit_reservations(session, checkout)

        # Update Payment, Checkout, Cart, and Coupon usage atomically
        pay.order_id = order.id
        pay.status = "CAPTURED"
        pay.captured_at = now
        session.add(
            PaymentTransaction(
                payment_id=pay.id,
                transaction_type="CAPTURE",
                transaction_reference=f"SBX-CAP-{uuid.uuid4().hex[:10].upper()}",
                provider_transaction_id=pay.provider_payment_id,
                idempotency_key=f"cap_{payload.event_id}",
                amount=pay.amount,
                currency=pay.currency,
                status="SUCCESS",
                redacted_response_json={"sandbox": True, "captured": True},
            )
        )

        checkout.order_id = order.id
        checkout.payment_status = "CAPTURED"
        checkout.paid_at = now
        self._transition(
            session,
            checkout,
            "PAID",
            actor_type="PAYMENT_WEBHOOK",
            actor_id=payload.event_id,
            reason=f"Sandbox payment captured; order {order.order_number} created",
            metadata={"order_id": str(order.id), "order_number": order.order_number},
        )

        cart = await session.get(Cart, checkout.cart_id)
        if cart is not None and cart.status == "ACTIVE":
            cart.status = "CONVERTED"
            cart.version += 1

        # Record atomic CouponRedemption rows (increment used_count only if not already reserved)
        already_reserved = bool(snapshot.get("coupons_reserved"))
        applied_coupons_snap = list(snapshot.get("applied_coupons") or [])
        if applied_coupons_snap:
            codes_to_redeem = sorted(
                {str(c["code"]).upper() for c in applied_coupons_snap if c.get("code")}
            )
            locked_coupons = list(
                (
                    await session.execute(
                        select(Coupon)
                        .where(Coupon.code.in_(codes_to_redeem))
                        .order_by(Coupon.id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            coupons_by_code = {c.code.upper(): c for c in locked_coupons}
            for c_snap in applied_coupons_snap:
                c_code = str(c_snap.get("code", "")).upper()
                coupon = coupons_by_code.get(c_code)
                if coupon is None:
                    continue
                if not already_reserved:
                    coupon.used_count += 1
                session.add(
                    CouponRedemption(
                        coupon_id=coupon.id,
                        user_id=checkout.user_id,
                        order_id=order.id,
                        checkout_session_id=checkout.id,
                        coupon_code=coupon.code,
                        discount_amount=quantize_inr(Decimal(str(c_snap.get("discount_inr", "0")))),
                        platform_funded_amount=quantize_inr(
                            Decimal(str(c_snap.get("platform_funded_inr", "0")))
                        ),
                        merchant_funded_amount=quantize_inr(
                            Decimal(str(c_snap.get("merchant_funded_inr", "0")))
                        ),
                        currency=checkout.currency,
                    )
                )
        elif checkout.coupon_code:
            coupon = (
                await session.execute(
                    select(Coupon).where(Coupon.code == checkout.coupon_code).with_for_update()
                )
            ).scalar_one_or_none()
            if coupon is not None:
                if not already_reserved:
                    coupon.used_count += 1
                session.add(
                    CouponRedemption(
                        coupon_id=coupon.id,
                        user_id=checkout.user_id,
                        order_id=order.id,
                        checkout_session_id=checkout.id,
                        coupon_code=coupon.code,
                        discount_amount=checkout.discount_amount,
                        platform_funded_amount=checkout.discount_amount,
                        merchant_funded_amount=ZERO,
                        currency=checkout.currency,
                    )
                )

        session.add(
            AuditLog(
                actor_type="SYSTEM",
                actor_id=payload.event_id,
                action="ORDER_CREATED_FROM_CHECKOUT",
                resource_type="order",
                resource_id=str(order.id),
                metadata_json={
                    "order_number": order.order_number,
                    "checkout_id": str(checkout.id),
                    "payment_reference": payload.payment_reference,
                    "total_amount_inr": str(order.total_amount),
                    "sandbox": True,
                },
            )
        )

        webhook.processing_status = "PROCESSED"
        webhook.processed_at = now
        await session.commit()

        return SandboxWebhookResponse(
            event_id=payload.event_id,
            event_type=payload.event_type,
            processing_status="PROCESSED",
            duplicate_event=False,
            payment_reference=payload.payment_reference,
            payment_status=pay.status,
            checkout_id=checkout.id,
            checkout_status=checkout.status,
            order_id=order.id,
            order_number=order.order_number,
            message=f"Sandbox payment captured and order {order.order_number} created.",
        )

    async def get_payment_status(
        self,
        session: AsyncSession,
        payment_reference: str,
        *,
        user_id: uuid.UUID | None = None,
    ) -> SandboxPaymentSummary:
        pay = (
            await session.execute(
                select(Payment).where(Payment.transaction_reference == payment_reference)
            )
        ).scalar_one_or_none()
        if pay is None:
            raise NotFoundError(f"Payment '{payment_reference}' was not found.")

        order_number: str | None = None
        order_owner_id: uuid.UUID | None = None
        if pay.order_id is not None:
            order_obj = await session.get(Order, pay.order_id)
            if order_obj is not None:
                order_number = order_obj.order_number
                order_owner_id = order_obj.user_id

        checkout_status: str | None = None
        checkout_owner_id: uuid.UUID | None = None
        if pay.checkout_session_id is not None:
            chk = await session.get(CheckoutSession, pay.checkout_session_id)
            if chk is not None:
                checkout_status = chk.status
                checkout_owner_id = chk.user_id

        owner_id = checkout_owner_id or order_owner_id
        if user_id is not None and owner_id is not None and owner_id != user_id:
            raise AppError(
                "You are not authorized to access this payment.",
                error_code="PAYMENT_OWNERSHIP_DENIED",
                status_code=403,
            )

        return SandboxPaymentSummary(
            payment_id=pay.id,
            payment_reference=pay.transaction_reference or payment_reference,
            provider=pay.provider,
            payment_method=pay.payment_method,
            status=pay.status,
            amount_inr=pay.amount,
            currency=pay.currency,
            upi_vpa_masked=pay.upi_vpa_masked,
            order_id=pay.order_id,
            order_number=order_number,
            checkout_session_id=pay.checkout_session_id,
            checkout_status=checkout_status,
            captured_at=pay.captured_at,
            failure_reason=pay.failure_reason,
        )
