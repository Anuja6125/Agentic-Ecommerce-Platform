from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.autonomous_ops.models import GrowthCampaign, GrowthCampaignEvent
from app.domains.autonomous_ops.schemas import (
    CampaignRecommendRequest,
    GrowthCampaignListResponse,
    GrowthCampaignRead,
    GrowthInsightsResponse,
)
from app.domains.cart.models import AppliedCoupon, Cart
from app.domains.merchants.models import Merchant
from app.domains.orders.models import Order, OrderItem
from app.domains.payments.models import Refund
from app.domains.users.models import User, UserConsent
from app.modules.autonomous_ops.framework import AutonomousOpsFramework, OpsAgentRunResult
from app.modules.post_purchase.notifications import NotificationDispatcher

ZERO = Decimal("0.00")
TWO_DP = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class GrowthMarginAgentService:
    """Growth & Margin Optimization Agent with deterministic financial & consent guardrails."""

    def __init__(
        self,
        framework: AutonomousOpsFramework,
        notifications: NotificationDispatcher | None = None,
    ) -> None:
        self._framework = framework
        self._notifications = notifications or NotificationDispatcher()

    async def compute_growth_insights(self, session: AsyncSession) -> GrowthInsightsResponse:
        """Compute live platform analytics directly from PostgreSQL carts, orders & refunds."""
        total_carts = int((await session.execute(select(func.count(Cart.id)))).scalar_one() or 0)
        abandoned_carts = int(
            (
                await session.execute(
                    select(func.count(Cart.id)).where(Cart.status.in_(("ACTIVE", "ABANDONED")))
                )
            ).scalar_one()
            or 0
        )
        converted_carts = int(
            (
                await session.execute(select(func.count(Cart.id)).where(Cart.status == "CONVERTED"))
            ).scalar_one()
            or 0
        )
        abandonment_rate = (
            _q((Decimal(abandoned_carts) / Decimal(total_carts)) * Decimal("100"))
            if total_carts > 0
            else ZERO
        )
        conversion_rate = (
            _q((Decimal(converted_carts) / Decimal(total_carts)) * Decimal("100"))
            if total_carts > 0
            else ZERO
        )

        total_orders = int(
            (
                await session.execute(
                    select(func.count(Order.id)).where(Order.deleted_at.is_(None))
                )
            ).scalar_one()
            or 0
        )
        avg_order_raw = (
            await session.execute(
                select(func.coalesce(func.avg(Order.total_amount), 0)).where(
                    Order.deleted_at.is_(None)
                )
            )
        ).scalar_one()
        aov = _q(Decimal(str(avg_order_raw or 0)))

        cancelled_orders = int(
            (
                await session.execute(
                    select(func.count(Order.id)).where(
                        Order.status == "CANCELLED", Order.deleted_at.is_(None)
                    )
                )
            ).scalar_one()
            or 0
        )
        total_refunds = int(
            (
                await session.execute(
                    select(func.count(Refund.id)).where(
                        Refund.status.notin_(("FAILED", "REJECTED"))
                    )
                )
            ).scalar_one()
            or 0
        )
        refund_rate = (
            _q((Decimal(total_refunds) / Decimal(total_orders)) * Decimal("100"))
            if total_orders > 0
            else ZERO
        )
        cancel_rate = (
            _q((Decimal(cancelled_orders) / Decimal(total_orders)) * Decimal("100"))
            if total_orders > 0
            else ZERO
        )

        # Repeat customers (users with >= 2 orders)
        user_order_counts = (
            await session.execute(
                select(Order.user_id, func.count(Order.id))
                .where(Order.deleted_at.is_(None))
                .group_by(Order.user_id)
            )
        ).all()
        repeat_customers = sum(1 for _, cnt in user_order_counts if cnt >= 2)
        single_order_customers = sum(1 for _, cnt in user_order_counts if cnt == 1)

        coupon_redemptions = int(
            (await session.execute(select(func.count(AppliedCoupon.id)))).scalar_one() or 0
        )

        # Merchant performance
        merch_rows = (
            await session.execute(
                select(
                    Merchant.id,
                    Merchant.name,
                    func.count(OrderItem.id),
                    func.coalesce(func.sum(OrderItem.line_total), 0),
                )
                .join(OrderItem, OrderItem.merchant_id == Merchant.id)
                .group_by(Merchant.id, Merchant.name)
                .order_by(func.sum(OrderItem.line_total).desc())
                .limit(10)
            )
        ).all()
        merchant_perf = [
            {
                "merchant_id": str(r[0]),
                "merchant_name": r[1],
                "items_sold": int(r[2]),
                "gmv_inr": str(_q(Decimal(str(r[3])))),
            }
            for r in merch_rows
        ]

        # Top products
        prod_rows = (
            await session.execute(
                select(
                    OrderItem.product_name_snapshot,
                    func.sum(OrderItem.quantity),
                    func.sum(OrderItem.line_total),
                )
                .group_by(OrderItem.product_name_snapshot)
                .order_by(func.sum(OrderItem.quantity).desc())
                .limit(5)
            )
        ).all()
        top_products = [
            {
                "product_name": r[0],
                "units_sold": int(r[1] or 0),
                "revenue_inr": str(_q(Decimal(str(r[2] or 0)))),
            }
            for r in prod_rows
        ]

        opportunities: list[str] = []
        if abandoned_carts > 0:
            opportunities.append(
                f"{abandoned_carts} abandoned/active cart(s) eligible "
                "for margin-guarded reminder campaign."
            )
        if single_order_customers > 0:
            opportunities.append(
                f"{single_order_customers} first-time buyer(s) eligible "
                "for reorder/retention offer."
            )
        if refund_rate > Decimal("15.00"):
            opportunities.append(
                f"Elevated refund rate ({refund_rate}%) — tighten promo "
                "eligibility on high-return SKUs."
            )

        settings = get_settings()
        return GrowthInsightsResponse(
            generated_at=utc_now(),
            total_carts=total_carts,
            abandoned_carts=abandoned_carts,
            abandonment_rate_pct=abandonment_rate,
            total_orders=total_orders,
            checkout_conversion_pct=conversion_rate,
            repeat_customers=repeat_customers,
            average_order_value_inr=aov,
            coupon_redemptions=coupon_redemptions,
            refund_rate_pct=refund_rate,
            cancellation_rate_pct=cancel_rate,
            merchant_performance=merchant_perf,
            top_products=top_products,
            retention_cohorts=[
                {"cohort": "single_order_buyers", "count": single_order_customers},
                {"cohort": "repeat_buyers_2_plus", "count": repeat_customers},
                {"cohort": "abandoned_cart_shoppers", "count": abandoned_carts},
            ],
            recommended_opportunities=opportunities
            or ["Monitor funnel; conversion metrics healthy."],
            guardrail_limits={
                "daily_spend_cap_inr": f"{settings.growth_daily_spend_cap_inr:.2f}",
                "min_contribution_margin_pct": f"{settings.growth_min_contribution_margin_pct:.2f}",
                "max_discount_per_order_inr": f"{settings.growth_max_discount_per_order_inr:.2f}",
                "max_discount_per_customer_inr": (
                    f"{settings.growth_max_discount_per_customer_inr:.2f}"
                ),
            },
        )

    async def recommend_campaign(
        self,
        session: AsyncSession,
        req: CampaignRecommendRequest,
        *,
        actor_id: str,
    ) -> GrowthCampaignRead:
        """Create a margin-guarded campaign recommendation requiring human approval."""
        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(GrowthCampaign)
                    .where(GrowthCampaign.idempotency_key == req.idempotency_key)
                    .options(selectinload(GrowthCampaign.events))
                )
            ).scalar_one_or_none()
            if existing is not None:
                return GrowthCampaignRead.model_validate(existing)

        settings = get_settings()
        daily_cap = _q(Decimal(str(settings.growth_daily_spend_cap_inr)))
        min_margin = _q(Decimal(str(settings.growth_min_contribution_margin_pct)))
        max_order_disc = _q(Decimal(str(settings.growth_max_discount_per_order_inr)))
        max_cust_disc = _q(Decimal(str(settings.growth_max_discount_per_customer_inr)))

        # 1. Duplicate campaign prevention (same type + cohort + merchant still active/pending)
        dup_stmt = select(GrowthCampaign).where(
            GrowthCampaign.campaign_type == req.campaign_type,
            GrowthCampaign.target_cohort == req.target_cohort,
            GrowthCampaign.status.in_(("PENDING_APPROVAL", "APPROVED", "ACTIVE")),
        )
        if req.merchant_id is not None:
            dup_stmt = dup_stmt.where(GrowthCampaign.merchant_id == req.merchant_id)
        else:
            dup_stmt = dup_stmt.where(GrowthCampaign.merchant_id.is_(None))
        if (await session.execute(dup_stmt.limit(1))).scalar_one_or_none() is not None:
            raise AppError(
                f"A {req.campaign_type} campaign for cohort "
                f"'{req.target_cohort}' is already pending or active.",
                error_code="DUPLICATE_GROWTH_CAMPAIGN",
                status_code=409,
            )

        # 2. Deterministic Margin & Spend Guardrails
        violations: list[str] = []
        estimated_margin = _q(req.assumed_gross_margin_pct - req.discount_pct)
        if estimated_margin < min_margin:
            violations.append(
                f"Estimated contribution margin {estimated_margin}% is below minimum {min_margin}%."
            )
        if req.max_discount_per_order_inr > max_order_disc:
            violations.append(
                f"Max discount per order ₹{req.max_discount_per_order_inr} "
                f"exceeds limit ₹{max_order_disc}."
            )
        if req.max_discount_per_customer_inr > max_cust_disc:
            violations.append(
                f"Max discount per customer ₹{req.max_discount_per_customer_inr} "
                f"exceeds limit ₹{max_cust_disc}."
            )

        day_start = utc_now() - timedelta(hours=24)
        allocated_today_raw = (
            await session.execute(
                select(func.coalesce(func.sum(GrowthCampaign.budget_cap_inr), 0)).where(
                    GrowthCampaign.created_at >= day_start,
                    GrowthCampaign.status.notin_(("REJECTED", "PAUSED")),
                )
            )
        ).scalar_one()
        allocated_today = _q(Decimal(str(allocated_today_raw or 0)))
        if allocated_today + req.budget_cap_inr > daily_cap:
            violations.append(
                f"Campaign budget ₹{req.budget_cap_inr} plus today's allocated ₹{allocated_today} "
                f"exceeds daily marketing spend cap ₹{daily_cap}."
            )

        if violations:
            raise AppError(
                "Campaign rejected by deterministic margin & budget guardrails: "
                + " ".join(violations),
                error_code="GROWTH_GUARDRAIL_VIOLATION",
                status_code=422,
                details={"violations": violations},
            )

        # Resolve target users from real database cohort
        target_users: list[str] = []
        if req.campaign_type == "ABANDONED_CART":
            rows = (
                await session.execute(
                    select(Cart.user_id)
                    .where(Cart.status.in_(("ACTIVE", "ABANDONED")), Cart.user_id.is_not(None))
                    .distinct()
                    .limit(50)
                )
            ).all()
            target_users = [str(r[0]) for r in rows if r[0]]
        if not target_users:
            u_rows = (await session.execute(select(User.id).limit(20))).all()
            target_users = [str(r[0]) for r in u_rows]

        code = f"CMP-{utc_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        msg_template = req.message_template or (
            f"Special {req.discount_pct:.0f}% offer "
            f"(up to ₹{req.max_discount_per_order_inr:.0f} off) "
            f"for {req.target_cohort}. Complete your order today!"
        )

        camp = GrowthCampaign(
            campaign_code=code,
            name=req.name or f"{req.campaign_type.replace('_', ' ').title()} ({req.target_cohort})",
            campaign_type=req.campaign_type,
            target_cohort=req.target_cohort,
            merchant_id=req.merchant_id,
            status="PENDING_APPROVAL",
            budget_cap_inr=_q(req.budget_cap_inr),
            spent_inr=ZERO,
            discount_pct=_q(req.discount_pct),
            max_discount_per_order_inr=_q(req.max_discount_per_order_inr),
            max_discount_per_customer_inr=_q(req.max_discount_per_customer_inr),
            estimated_margin_pct=estimated_margin,
            min_margin_pct=min_margin,
            guardrail_passed=True,
            guardrail_notes=(
                "All contribution margin, discount, and daily budget guardrails passed."
            ),
            message_template=msg_template,
            target_user_ids_json=target_users,
            simulated=True,
            idempotency_key=req.idempotency_key,
        )
        session.add(camp)
        await session.flush()

        approval = await self._framework.create_approval(
            session,
            agent_name="growth_margin_agent",
            action_type="GROWTH_CAMPAIGN_APPROVAL",
            resource_type="GROWTH_CAMPAIGN",
            resource_id=str(camp.id),
            title=f"Approve Growth Campaign: {camp.name}",
            summary=(
                f"Budget cap ₹{camp.budget_cap_inr}, Discount {camp.discount_pct}%, "
                f"Est Margin {camp.estimated_margin_pct}% (>= {min_margin}%)."
            ),
            risk_level="MEDIUM",
            estimated_financial_impact_inr=camp.budget_cap_inr,
            requested_by=actor_id,
            payload={"campaign_id": str(camp.id), "campaign_code": code},
        )
        camp.approval_id = approval.id

        await self._framework.write_audit(
            session,
            actor_type="AGENT",
            actor_id=actor_id,
            action="GROWTH_CAMPAIGN_RECOMMENDED",
            resource_type="GROWTH_CAMPAIGN",
            resource_id=str(camp.id),
            after_state={
                "campaign_code": code,
                "status": "PENDING_APPROVAL",
                "budget_cap_inr": str(camp.budget_cap_inr),
                "estimated_margin_pct": str(estimated_margin),
            },
        )
        await session.commit()
        return await self._load_campaign_read(session, camp.id)

    async def _load_campaign_read(
        self, session: AsyncSession, campaign_id: uuid.UUID
    ) -> GrowthCampaignRead:
        camp = (
            await session.execute(
                select(GrowthCampaign)
                .where(GrowthCampaign.id == campaign_id)
                .options(selectinload(GrowthCampaign.events))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if camp is None:
            raise AppError(
                "Growth campaign not found.", error_code="CAMPAIGN_NOT_FOUND", status_code=404
            )
        return GrowthCampaignRead.model_validate(camp)

    async def list_campaigns(
        self, session: AsyncSession, *, status: str | None = None, limit: int = 50
    ) -> GrowthCampaignListResponse:
        stmt = (
            select(GrowthCampaign)
            .options(selectinload(GrowthCampaign.events))
            .order_by(GrowthCampaign.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if status:
            stmt = stmt.where(GrowthCampaign.status == status)
        rows = list((await session.execute(stmt)).scalars().all())
        return GrowthCampaignListResponse(
            total=len(rows),
            campaigns=[GrowthCampaignRead.model_validate(r) for r in rows],
        )

    async def approve_campaign(
        self,
        session: AsyncSession,
        campaign_id: uuid.UUID,
        *,
        actor_id: str,
        notes: str | None = None,
    ) -> GrowthCampaignRead:
        camp = (
            await session.execute(
                select(GrowthCampaign).where(GrowthCampaign.id == campaign_id).with_for_update()
            )
        ).scalar_one_or_none()
        if camp is None:
            raise AppError(
                "Growth campaign not found.", error_code="CAMPAIGN_NOT_FOUND", status_code=404
            )
        if camp.status != "PENDING_APPROVAL":
            raise AppError(
                f"Campaign {camp.campaign_code} cannot be approved from status '{camp.status}'.",
                error_code="INVALID_CAMPAIGN_STATE",
                status_code=409,
            )
        if not camp.guardrail_passed:
            raise AppError(
                "Campaign failed margin/budget guardrails and cannot be approved.",
                error_code="GROWTH_GUARDRAIL_VIOLATION",
                status_code=422,
            )

        if camp.approval_id is not None:
            await self._framework.decide_approval(
                session, camp.approval_id, approved=True, decided_by=actor_id, notes=notes
            )
        else:
            camp.status = "APPROVED"
            camp.approved_by = actor_id
            camp.approved_at = utc_now()
            await session.commit()

        session.add(
            GrowthCampaignEvent(
                campaign_id=camp.id,
                event_type="APPROVED",
                consent_verified=False,
                simulated=True,
                metadata_json={"approved_by": actor_id, "notes": notes},
            )
        )
        await session.commit()
        return await self._load_campaign_read(session, camp.id)

    async def activate_campaign(
        self,
        session: AsyncSession,
        campaign_id: uuid.UUID,
        *,
        actor_id: str,
    ) -> GrowthCampaignRead:
        """Activate an APPROVED campaign, strictly enforcing DPDP MARKETING_WHATSAPP consent."""
        camp = (
            await session.execute(
                select(GrowthCampaign).where(GrowthCampaign.id == campaign_id).with_for_update()
            )
        ).scalar_one_or_none()
        if camp is None:
            raise AppError(
                "Growth campaign not found.", error_code="CAMPAIGN_NOT_FOUND", status_code=404
            )
        if camp.status != "APPROVED":
            raise AppError(
                f"Campaign {camp.campaign_code} must be APPROVED before "
                f"activation (current: {camp.status}).",
                error_code="CAMPAIGN_NOT_APPROVED",
                status_code=409,
            )

        now = utc_now()
        camp.status = "ACTIVE"
        camp.activated_at = now
        session.add(
            GrowthCampaignEvent(
                campaign_id=camp.id,
                event_type="ACTIVATED",
                consent_verified=False,
                simulated=True,
                metadata_json={"activated_by": actor_id},
            )
        )

        # Deliver simulated messages ONLY to users with explicit MARKETING_WHATSAPP consent
        sent_count = 0
        skipped_count = 0
        per_user_cost = _q(min(camp.max_discount_per_order_inr, Decimal("50.00")))

        for raw_uid in camp.target_user_ids_json or []:
            try:
                uid = uuid.UUID(raw_uid)
            except ValueError:
                continue

            consent = (
                await session.execute(
                    select(UserConsent)
                    .where(
                        UserConsent.user_id == uid,
                        UserConsent.consent_type == "MARKETING_WHATSAPP",
                        UserConsent.granted.is_(True),
                        UserConsent.revoked_at.is_(None),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()

            if consent is None:
                skipped_count += 1
                session.add(
                    GrowthCampaignEvent(
                        campaign_id=camp.id,
                        user_id=uid,
                        event_type="SKIPPED_NO_CONSENT",
                        consent_verified=False,
                        simulated=True,
                        metadata_json={"reason": "Missing DPDP MARKETING_WHATSAPP consent"},
                        idempotency_key=f"cmp-skip:{camp.id}:{uid}",
                    )
                )
                continue

            if camp.spent_inr + per_user_cost > camp.budget_cap_inr:
                session.add(
                    GrowthCampaignEvent(
                        campaign_id=camp.id,
                        user_id=uid,
                        event_type="BUDGET_CAPPED",
                        consent_verified=True,
                        simulated=True,
                        metadata_json={"budget_cap_inr": str(camp.budget_cap_inr)},
                    )
                )
                break

            await self._notifications.dispatch_event(
                session,
                user_id=uid,
                notification_type="GROWTH_CAMPAIGN_OFFER",
                title=f"{camp.name} (Simulated Promo)",
                body=f"{camp.message_template} [Simulated growth campaign — no real spend]",
                dedup_base_key=f"GROWTH_CAMPAIGN:{camp.id}:{uid}",
                reference_type="GROWTH_CAMPAIGN",
                reference_id=str(camp.id),
                metadata={"campaign_code": camp.campaign_code, "simulated": True},
            )
            camp.spent_inr = _q(camp.spent_inr + per_user_cost)
            sent_count += 1
            session.add(
                GrowthCampaignEvent(
                    campaign_id=camp.id,
                    user_id=uid,
                    event_type="SENT_SIMULATED",
                    consent_verified=True,
                    simulated=True,
                    metadata_json={"estimated_spend_inr": str(per_user_cost)},
                    idempotency_key=f"cmp-sent:{camp.id}:{uid}",
                )
            )

        await self._framework.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="GROWTH_CAMPAIGN_ACTIVATED",
            resource_type="GROWTH_CAMPAIGN",
            resource_id=str(camp.id),
            after_state={
                "status": "ACTIVE",
                "sent_simulated": sent_count,
                "skipped_no_consent": skipped_count,
                "spent_inr": str(camp.spent_inr),
            },
        )
        await session.commit()
        return await self._load_campaign_read(session, camp.id)

    async def run_scheduled_growth_analysis(
        self, session: AsyncSession, *, actor_id: str
    ) -> OpsAgentRunResult:
        insights = await self.compute_growth_insights(session)
        return OpsAgentRunResult(
            summary=(
                f"Growth insights computed: {insights.total_orders} orders, "
                f"{insights.abandoned_carts} abandoned carts, "
                f"AOV ₹{insights.average_order_value_inr}."
            ),
            actions_proposed=[{"opportunity": opp} for opp in insights.recommended_opportunities],
            tool_calls=[
                {
                    "tool_name": "ops_compute_growth_insights",
                    "input": {},
                    "output": {
                        "total_orders": insights.total_orders,
                        "abandoned_carts": insights.abandoned_carts,
                    },
                    "status": "SUCCESS",
                    "duration_ms": 6,
                }
            ],
            simulated=False,
            output_payload=insights.model_dump(mode="json"),
        )
