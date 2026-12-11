from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.autonomous_ops.models import (
    CatalogQualityReport,
    FinanceReconciliationBatch,
    FinanceReconciliationItem,
    FraudRiskFinding,
)
from app.domains.autonomous_ops.schemas import (
    FraudRiskFindingListResponse,
    FraudRiskFindingRead,
    ReconciliationBatchListResponse,
    ReconciliationBatchRead,
    ReconciliationRunRequest,
    RiskFindingReviewRequest,
)
from app.domains.cart.models import AppliedCoupon
from app.domains.orders.models import Order, RefundRequest
from app.domains.payments.models import Payment, PaymentWebhook, Refund, SettlementRecord
from app.modules.autonomous_ops.framework import AutonomousOpsFramework, OpsAgentRunResult

ZERO = Decimal("0.00")
TWO_DP = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


class FinanceFraudSentinelService:
    """Deterministic Financial Reconciliation & Explainable Risk Flagging Sentinel."""

    def __init__(self, framework: AutonomousOpsFramework) -> None:
        self._framework = framework

    # ------------------------------------------------------------------
    # Financial Reconciliation (Never modifies captured payments or invents settlements)
    # ------------------------------------------------------------------

    async def run_reconciliation(
        self,
        session: AsyncSession,
        req: ReconciliationRunRequest,
        *,
        actor_id: str,
    ) -> ReconciliationBatchRead:
        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(FinanceReconciliationBatch)
                    .where(FinanceReconciliationBatch.idempotency_key == req.idempotency_key)
                    .options(selectinload(FinanceReconciliationBatch.items))
                )
            ).scalar_one_or_none()
            if existing is not None:
                return ReconciliationBatchRead.model_validate(existing)

        period_end = utc_now()
        period_start = period_end - timedelta(days=req.period_days)

        orders = list(
            (
                await session.execute(
                    select(Order).where(
                        Order.created_at >= period_start,
                        Order.deleted_at.is_(None),
                        Order.status.notin_(("CREATED", "PAYMENT_PENDING")),
                    )
                )
            )
            .scalars()
            .all()
        )
        payments = list(
            (
                await session.execute(
                    select(Payment).where(
                        Payment.created_at >= period_start,
                        Payment.status.in_(("CAPTURED", "PARTIALLY_REFUNDED", "REFUNDED")),
                    )
                )
            )
            .scalars()
            .all()
        )
        refunds = list(
            (await session.execute(select(Refund).where(Refund.created_at >= period_start)))
            .scalars()
            .all()
        )
        refund_requests = list(
            (
                await session.execute(
                    select(RefundRequest).where(RefundRequest.created_at >= period_start)
                )
            )
            .scalars()
            .all()
        )
        settlements = list(
            (
                await session.execute(
                    select(SettlementRecord).where(SettlementRecord.created_at >= period_start)
                )
            )
            .scalars()
            .all()
        )
        webhooks = list(
            (
                await session.execute(
                    select(PaymentWebhook).where(PaymentWebhook.created_at >= period_start)
                )
            )
            .scalars()
            .all()
        )

        batch = FinanceReconciliationBatch(
            batch_number=f"REC-{period_end.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
            period_start=period_start,
            period_end=period_end,
            status="COMPLETED",
            total_orders=len(orders),
            total_captured_payments=len(payments),
            total_refunds=len(refunds),
            total_settlement_records=len(settlements),
            idempotency_key=req.idempotency_key,
        )
        session.add(batch)
        await session.flush()

        payments_by_order: dict[uuid.UUID, list[Payment]] = {}
        for p in payments:
            if p.order_id is not None:
                payments_by_order.setdefault(p.order_id, []).append(p)

        refunds_by_payment: dict[uuid.UUID, list[Refund]] = {}
        refunds_by_req: dict[uuid.UUID, list[Refund]] = {}
        for r in refunds:
            refunds_by_payment.setdefault(r.payment_id, []).append(r)
            if r.refund_request_id is not None:
                refunds_by_req.setdefault(r.refund_request_id, []).append(r)

        matched = 0
        unmatched = 0
        total_discrepancy = ZERO

        # 1. Reconcile paid/confirmed orders against captured payments
        for order in orders:
            ord_payments = payments_by_order.get(order.id, [])
            if not ord_payments:
                unmatched += 1
                diff = _q(order.total_amount)
                total_discrepancy += diff
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="ORDER_PAYMENT",
                        reference_id=order.order_number,
                        order_id=order.id,
                        status="UNMATCHED",
                        expected_amount_inr=_q(order.total_amount),
                        actual_amount_inr=ZERO,
                        discrepancy_inr=diff,
                        details_json={
                            "reason": "Order has no linked captured payment record.",
                            "order_status": order.status,
                        },
                    )
                )
            else:
                captured_sum = _q(sum((p.amount for p in ord_payments), ZERO))
                diff = _q(abs(order.total_amount - captured_sum))
                if diff == ZERO:
                    matched += 1
                    item_status = "MATCHED"
                else:
                    unmatched += 1
                    total_discrepancy += diff
                    item_status = "DISCREPANCY"
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="ORDER_PAYMENT",
                        reference_id=order.order_number,
                        order_id=order.id,
                        payment_id=ord_payments[0].id,
                        status=item_status,
                        expected_amount_inr=_q(order.total_amount),
                        actual_amount_inr=captured_sum,
                        discrepancy_inr=diff,
                        details_json={"payment_count": len(ord_payments)},
                    )
                )

        # 2. Detect orphan captured payments without orders
        order_ids = {o.id for o in orders}
        for p in payments:
            if p.order_id is None or p.order_id not in order_ids:
                unmatched += 1
                diff = _q(p.amount)
                total_discrepancy += diff
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="ORPHAN_PAYMENT",
                        reference_id=p.transaction_reference or str(p.id),
                        payment_id=p.id,
                        status="UNMATCHED",
                        expected_amount_inr=ZERO,
                        actual_amount_inr=_q(p.amount),
                        discrepancy_inr=diff,
                        details_json={
                            "reason": "Captured payment has no matching order in period."
                        },
                    )
                )

        # 3. Reconcile refunds vs captured payment ceiling
        for p in payments:
            p_refunds = [r for r in refunds_by_payment.get(p.id, []) if r.status == "SUCCEEDED"]
            if not p_refunds:
                continue
            ref_sum = _q(sum((r.amount for r in p_refunds), ZERO))
            if ref_sum > p.amount:
                unmatched += 1
                diff = _q(ref_sum - p.amount)
                total_discrepancy += diff
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="PAYMENT_REFUND_CEILING",
                        reference_id=p.transaction_reference or str(p.id),
                        order_id=p.order_id,
                        payment_id=p.id,
                        status="DISCREPANCY",
                        expected_amount_inr=_q(p.amount),
                        actual_amount_inr=ref_sum,
                        discrepancy_inr=diff,
                        details_json={"reason": "Succeeded refunds exceed captured payment."},
                    )
                )
            else:
                matched += 1
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="PAYMENT_REFUND_CEILING",
                        reference_id=p.transaction_reference or str(p.id),
                        order_id=p.order_id,
                        payment_id=p.id,
                        status="MATCHED",
                        expected_amount_inr=_q(p.amount),
                        actual_amount_inr=ref_sum,
                        discrepancy_inr=ZERO,
                        details_json={"succeeded_refund_count": len(p_refunds)},
                    )
                )

        # 4. Reconcile refund requests vs executed refunds
        for rr in refund_requests:
            linked = refunds_by_req.get(rr.id, [])
            if not linked:
                unmatched += 1
                total_discrepancy += _q(rr.amount)
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="REFUND_REQUEST",
                        reference_id=str(rr.id),
                        order_id=rr.order_id,
                        status="UNMATCHED",
                        expected_amount_inr=_q(rr.amount),
                        actual_amount_inr=ZERO,
                        discrepancy_inr=_q(rr.amount),
                        details_json={"reason": "RefundRequest has no linked Refund execution."},
                    )
                )

        # 5. Detect duplicate / failed webhook events
        for wh in webhooks:
            if wh.processing_status in {"FAILED", "IGNORED"}:
                unmatched += 1
                session.add(
                    FinanceReconciliationItem(
                        batch_id=batch.id,
                        record_type="PAYMENT_WEBHOOK",
                        reference_id=wh.event_id,
                        payment_id=wh.payment_id,
                        status="DUPLICATE" if wh.processing_status == "IGNORED" else "UNMATCHED",
                        expected_amount_inr=ZERO,
                        actual_amount_inr=ZERO,
                        discrepancy_inr=ZERO,
                        details_json={
                            "event_type": wh.event_type,
                            "processing_status": wh.processing_status,
                        },
                    )
                )

        batch.matched_records = matched
        batch.unmatched_records = unmatched
        batch.total_discrepancy_inr = _q(total_discrepancy)
        batch.status = (
            "DISCREPANCY_FOUND" if unmatched > 0 or total_discrepancy > ZERO else "COMPLETED"
        )
        batch.summary_json = {
            "settlement_note": (
                "No live bank settlement feed configured; only persisted "
                "settlement_records were counted."
                if not settlements
                else f"Reconciled {len(settlements)} persisted settlement record(s)."
            ),
            "webhooks_checked": len(webhooks),
        }

        if req.run_fraud_scan:
            await self.scan_risk_findings(session, actor_id=actor_id, commit=False)

        await self._framework.write_audit(
            session,
            actor_type="AGENT",
            actor_id=actor_id,
            action="FINANCE_RECONCILIATION_RUN",
            resource_type="FINANCE_RECONCILIATION_BATCH",
            resource_id=str(batch.id),
            after_state={
                "batch_number": batch.batch_number,
                "status": batch.status,
                "matched": matched,
                "unmatched": unmatched,
                "total_discrepancy_inr": str(batch.total_discrepancy_inr),
            },
        )
        await session.commit()
        return await self.get_batch(session, batch.id)

    async def list_batches(
        self, session: AsyncSession, *, limit: int = 30
    ) -> ReconciliationBatchListResponse:
        rows = list(
            (
                await session.execute(
                    select(FinanceReconciliationBatch)
                    .options(selectinload(FinanceReconciliationBatch.items))
                    .order_by(FinanceReconciliationBatch.created_at.desc())
                    .limit(min(max(limit, 1), 100))
                )
            )
            .scalars()
            .all()
        )
        return ReconciliationBatchListResponse(
            total=len(rows),
            batches=[ReconciliationBatchRead.model_validate(r) for r in rows],
        )

    async def get_batch(
        self, session: AsyncSession, batch_id: uuid.UUID
    ) -> ReconciliationBatchRead:
        batch = (
            await session.execute(
                select(FinanceReconciliationBatch)
                .where(FinanceReconciliationBatch.id == batch_id)
                .options(selectinload(FinanceReconciliationBatch.items))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if batch is None:
            raise AppError(
                f"Reconciliation batch {batch_id} not found.",
                error_code="RECONCILIATION_BATCH_NOT_FOUND",
                status_code=404,
            )
        return ReconciliationBatchRead.model_validate(batch)

    # ------------------------------------------------------------------
    # Explainable Deterministic Fraud & Risk Flagging (RISK_FLAGGED only)
    # ------------------------------------------------------------------

    async def _create_finding_if_new(
        self,
        session: AsyncSession,
        *,
        rule_id: str,
        entity_type: str,
        entity_id: str,
        severity: str,
        evidence: dict[str, Any],
        recommended_action: str,
    ) -> FraudRiskFinding | None:
        idem = f"{rule_id}:{entity_type}:{entity_id}"[:120]
        existing = (
            await session.execute(
                select(FraudRiskFinding).where(FraudRiskFinding.idempotency_key == idem)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return None

        finding = FraudRiskFinding(
            finding_number=f"RSK-{utc_now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
            rule_id=rule_id,
            entity_type=entity_type,
            entity_id=entity_id,
            label="RISK_FLAGGED",
            severity=severity,
            evidence_json=evidence,
            recommended_action=recommended_action,
            review_status="PENDING_REVIEW",
            detected_at=utc_now(),
            idempotency_key=idem,
        )
        session.add(finding)
        await session.flush()
        return finding

    async def scan_risk_findings(
        self,
        session: AsyncSession,
        *,
        actor_id: str,
        commit: bool = True,
    ) -> list[FraudRiskFindingRead]:
        """Run deterministic explainable risk rules; always label RISK_FLAGGED for human review."""
        now = utc_now()
        last_30d = now - timedelta(days=30)
        last_24h = now - timedelta(hours=24)
        created: list[FraudRiskFinding] = []
        settings = get_settings()

        # Rule 1: Repeated refund requests (>= 3 in 30 days per user)
        rep_refunds = (
            await session.execute(
                select(Order.user_id, func.count(Refund.id), func.sum(Refund.amount))
                .join(Order, Refund.order_id == Order.id)
                .where(Refund.created_at >= last_30d)
                .group_by(Order.user_id)
                .having(func.count(Refund.id) >= 3)
            )
        ).all()
        for uid, cnt, amt in rep_refunds:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_01_REPEAT_REFUNDS",
                entity_type="USER",
                entity_id=str(uid),
                severity="HIGH",
                evidence={
                    "refund_count_30d": int(cnt),
                    "total_refunded_inr": str(_q(Decimal(str(amt or 0)))),
                },
                recommended_action=(
                    "Human finance review required; hold automated refunds pending verification."
                ),
            )
            if f:
                created.append(f)

        # Rule 2: Excessive cancellations (>= 3 in 30 days)
        rep_cancels = (
            await session.execute(
                select(Order.user_id, func.count(Order.id))
                .where(Order.status == "CANCELLED", Order.created_at >= last_30d)
                .group_by(Order.user_id)
                .having(func.count(Order.id) >= 3)
            )
        ).all()
        for uid, cnt in rep_cancels:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_02_EXCESSIVE_CANCELLATIONS",
                entity_type="USER",
                entity_id=str(uid),
                severity="MEDIUM",
                evidence={"cancelled_orders_30d": int(cnt)},
                recommended_action="Review cancellation velocity and inventory hold patterns.",
            )
            if f:
                created.append(f)

        # Rule 3: Multiple refunds against one payment
        multi_rf = (
            await session.execute(
                select(Refund.payment_id, func.count(Refund.id), func.sum(Refund.amount))
                .group_by(Refund.payment_id)
                .having(func.count(Refund.id) >= 2)
            )
        ).all()
        for pid, cnt, amt in multi_rf:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_03_MULTI_REFUND_SINGLE_PAYMENT",
                entity_type="PAYMENT",
                entity_id=str(pid),
                severity="MEDIUM",
                evidence={
                    "refund_count": int(cnt),
                    "total_refund_inr": str(_q(Decimal(str(amt or 0)))),
                },
                recommended_action=(
                    "Verify partial refunds sum cleanly within captured payment ceiling."
                ),
            )
            if f:
                created.append(f)

        # Rule 4: Unusual order value (> 3x average order value & > ₹15,000)
        avg_val_raw = (
            await session.execute(select(func.coalesce(func.avg(Order.total_amount), 0)))
        ).scalar_one()
        avg_val = Decimal(str(avg_val_raw or 0))
        if avg_val > ZERO:
            threshold = max(avg_val * Decimal("3"), Decimal("15000.00"))
            high_orders = list(
                (
                    await session.execute(
                        select(Order).where(Order.total_amount > threshold).limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for o in high_orders:
                f = await self._create_finding_if_new(
                    session,
                    rule_id="FIN_RULE_04_UNUSUAL_ORDER_VALUE",
                    entity_type="ORDER",
                    entity_id=str(o.id),
                    severity="MEDIUM",
                    evidence={
                        "order_number": o.order_number,
                        "total_amount_inr": str(o.total_amount),
                        "platform_avg_inr": str(_q(avg_val)),
                    },
                    recommended_action=(
                        "Verify high-value order fulfillment and delivery signature."
                    ),
                )
                if f:
                    created.append(f)

        # Rule 5: High-frequency transactions (>= 5 orders in 24h)
        high_freq = (
            await session.execute(
                select(Order.user_id, func.count(Order.id))
                .where(Order.created_at >= last_24h)
                .group_by(Order.user_id)
                .having(func.count(Order.id) >= 5)
            )
        ).all()
        for uid, cnt in high_freq:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_05_HIGH_FREQ_TRANSACTIONS",
                entity_type="USER",
                entity_id=str(uid),
                severity="MEDIUM",
                evidence={"orders_last_24h": int(cnt)},
                recommended_action=(
                    "Inspect checkout velocity for automated abuse or duplicate retries."
                ),
            )
            if f:
                created.append(f)

        # Rule 6: Repeated failed payment attempts (>= 3 FAILED payments)
        failed_pays = (
            await session.execute(
                select(Payment.user_id, func.count(Payment.id))
                .where(Payment.status == "FAILED", Payment.created_at >= last_30d)
                .group_by(Payment.user_id)
                .having(func.count(Payment.id) >= 3)
            )
        ).all()
        for uid, cnt in failed_pays:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_06_REPEATED_FAILED_PAYMENTS",
                entity_type="USER",
                entity_id=str(uid),
                severity="HIGH",
                evidence={"failed_payments_30d": int(cnt)},
                recommended_action="Review failed payment attempts for payment-method probing.",
            )
            if f:
                created.append(f)

        # Rule 7: Refund/payment webhook replay or ignored events
        replayed_whs = list(
            (
                await session.execute(
                    select(PaymentWebhook)
                    .where(PaymentWebhook.processing_status.in_(("IGNORED", "FAILED")))
                    .limit(10)
                )
            )
            .scalars()
            .all()
        )
        for wh in replayed_whs:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_07_WEBHOOK_REPLAY_OR_FAILURE",
                entity_type="PAYMENT_WEBHOOK",
                entity_id=wh.event_id,
                severity="MEDIUM",
                evidence={"event_type": wh.event_type, "processing_status": wh.processing_status},
                recommended_action=(
                    "Audit webhook replay logs and verify idempotent settlement state."
                ),
            )
            if f:
                created.append(f)

        # Rule 8: Abnormal coupon usage or daily coupon limit alert
        coupon_sum_raw = (
            await session.execute(
                select(func.coalesce(func.sum(AppliedCoupon.discount_amount), 0)).where(
                    AppliedCoupon.created_at >= last_24h
                )
            )
        ).scalar_one()
        coupon_sum = _q(Decimal(str(coupon_sum_raw or 0)))
        coupon_limit = _q(Decimal(str(settings.finance_daily_coupon_limit_inr)))
        if coupon_sum >= coupon_limit * Decimal("0.80"):
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_08_DAILY_COUPON_LIMIT",
                entity_type="PLATFORM_FINANCE",
                entity_id=now.strftime("%Y-%m-%d"),
                severity="HIGH",
                evidence={
                    "daily_coupon_discount_inr": str(coupon_sum),
                    "daily_limit_inr": str(coupon_limit),
                },
                recommended_action="Review active coupons; daily coupon cap threshold approached.",
            )
            if f:
                created.append(f)

        # Rule 9: Merchant price anomalies from catalog quality reports
        anom_reports = list(
            (
                await session.execute(
                    select(CatalogQualityReport)
                    .where(CatalogQualityReport.price_anomalies > 0)
                    .limit(10)
                )
            )
            .scalars()
            .all()
        )
        for rep in anom_reports:
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_09_MERCHANT_PRICE_ANOMALY",
                entity_type="MERCHANT",
                entity_id=str(rep.merchant_id),
                severity="MEDIUM",
                evidence={
                    "report_id": str(rep.id),
                    "price_anomalies": rep.price_anomalies,
                    "counterfeit_flagged": rep.counterfeit_flagged,
                },
                recommended_action="Inspect merchant pricing feeds before catalog publication.",
            )
            if f:
                created.append(f)

        # Rule 10: Daily refund governance limit check
        daily_rf_raw = (
            await session.execute(
                select(func.coalesce(func.sum(Refund.amount), 0)).where(
                    Refund.created_at >= last_24h,
                    Refund.status.notin_(("FAILED", "REJECTED")),
                )
            )
        ).scalar_one()
        daily_rf = _q(Decimal(str(daily_rf_raw or 0)))
        rf_limit = _q(Decimal(str(settings.finance_daily_refund_limit_inr)))
        if daily_rf >= rf_limit * Decimal("0.80"):
            f = await self._create_finding_if_new(
                session,
                rule_id="FIN_RULE_10_DAILY_REFUND_LIMIT",
                entity_type="PLATFORM_FINANCE",
                entity_id=now.strftime("%Y-%m-%d"),
                severity="HIGH",
                evidence={"daily_refunds_inr": str(daily_rf), "daily_limit_inr": str(rf_limit)},
                recommended_action=(
                    "Escalate to Finance Lead; daily refund limit threshold reached."
                ),
            )
            if f:
                created.append(f)

        if commit:
            await session.commit()
        return [FraudRiskFindingRead.model_validate(x) for x in created]

    async def list_risk_findings(
        self,
        session: AsyncSession,
        *,
        review_status: str | None = None,
        severity: str | None = None,
        limit: int = 50,
    ) -> FraudRiskFindingListResponse:
        stmt = (
            select(FraudRiskFinding)
            .order_by(FraudRiskFinding.detected_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if review_status:
            stmt = stmt.where(FraudRiskFinding.review_status == review_status)
        if severity:
            stmt = stmt.where(FraudRiskFinding.severity == severity)
        rows = list((await session.execute(stmt)).scalars().all())
        return FraudRiskFindingListResponse(
            total=len(rows),
            findings=[FraudRiskFindingRead.model_validate(r) for r in rows],
        )

    async def review_risk_finding(
        self,
        session: AsyncSession,
        finding_id: uuid.UUID,
        req: RiskFindingReviewRequest,
        *,
        actor_id: str,
    ) -> FraudRiskFindingRead:
        finding = (
            await session.execute(
                select(FraudRiskFinding).where(FraudRiskFinding.id == finding_id).with_for_update()
            )
        ).scalar_one_or_none()
        if finding is None:
            raise AppError(
                f"Risk finding {finding_id} not found.",
                error_code="RISK_FINDING_NOT_FOUND",
                status_code=404,
            )
        before = finding.review_status
        finding.review_status = req.review_status
        finding.reviewed_by = actor_id
        finding.review_notes = req.review_notes
        finding.reviewed_at = utc_now()
        await self._framework.write_audit(
            session,
            actor_type="ADMIN",
            actor_id=actor_id,
            action="FRAUD_RISK_FINDING_REVIEWED",
            resource_type="FRAUD_RISK_FINDING",
            resource_id=str(finding.id),
            before_state={"review_status": before},
            after_state={"review_status": req.review_status, "review_notes": req.review_notes},
        )
        await session.commit()
        await session.refresh(finding)
        return FraudRiskFindingRead.model_validate(finding)

    async def run_scheduled_finance_sweep(
        self, session: AsyncSession, *, actor_id: str
    ) -> OpsAgentRunResult:
        batch = await self.run_reconciliation(
            session,
            ReconciliationRunRequest(period_days=30, run_fraud_scan=True),
            actor_id=actor_id,
        )
        return OpsAgentRunResult(
            summary=(
                f"Finance reconciliation batch {batch.batch_number} finished "
                f"(status={batch.status}, matched={batch.matched_records}, "
                f"unmatched={batch.unmatched_records}, discrepancy=₹{batch.total_discrepancy_inr})."
            ),
            tool_calls=[
                {
                    "tool_name": "ops_run_finance_reconciliation",
                    "input": {"period_days": 30},
                    "output": {
                        "batch_number": batch.batch_number,
                        "status": batch.status,
                        "unmatched": batch.unmatched_records,
                    },
                    "status": "SUCCESS",
                    "duration_ms": 10,
                }
            ],
            estimated_financial_impact_inr=batch.total_discrepancy_inr,
            requires_human_approval=batch.status == "DISCREPANCY_FOUND",
            simulated=False,
            output_payload={"batch_id": str(batch.id), "batch_number": batch.batch_number},
        )
