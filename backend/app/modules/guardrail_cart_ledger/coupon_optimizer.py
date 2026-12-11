from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import combinations

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.base import utc_now
from app.domains.cart.models import Coupon, CouponRedemption
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    ZERO,
    allocate_amount_proportionally,
    quantize_inr,
)

MAX_CANDIDATE_COUPONS = 16
MAX_STACK_SIZE = 3
MAX_COMBINATIONS_EVALUATED = 256


@dataclass(frozen=True)
class PricedCartLine:
    cart_item_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str
    product_id: uuid.UUID
    product_variant_id: uuid.UUID
    category_slug: str | None
    line_total_inr: Decimal


class EvaluatedCouponItem(BaseModel):
    coupon_id: uuid.UUID
    code: str
    description: str
    scope: str
    merchant_id: uuid.UUID | None = None
    category_slug: str | None = None
    discount_type: str
    discount_value: Decimal
    discount_inr: Decimal
    funding_source: str
    platform_funded_inr: Decimal
    merchant_funded_inr: Decimal
    is_stackable: bool
    stack_group: str | None = None
    explanation: str


class RejectedCouponItem(BaseModel):
    code: str
    reason_code: str
    reason_message: str
    scope: str | None = None
    merchant_id: uuid.UUID | None = None


class MerchantDiscountAllocation(BaseModel):
    merchant_id: uuid.UUID
    discount_inr: Decimal
    platform_funded_inr: Decimal
    merchant_funded_inr: Decimal
    applied_coupon_codes: list[str] = Field(default_factory=list)


class CouponOptimizationResult(BaseModel):
    currency: str = "INR"
    selected_coupons: list[EvaluatedCouponItem] = Field(default_factory=list)
    eligible_coupons: list[EvaluatedCouponItem] = Field(default_factory=list)
    rejected_coupons: list[RejectedCouponItem] = Field(default_factory=list)
    merchant_allocations: list[MerchantDiscountAllocation] = Field(default_factory=list)
    total_discount_inr: Decimal = ZERO
    total_platform_funded_inr: Decimal = ZERO
    total_merchant_funded_inr: Decimal = ZERO
    subtotal_inr: Decimal = ZERO
    delivery_charge_inr: Decimal = ZERO
    original_payable_inr: Decimal = ZERO
    optimized_payable_inr: Decimal = ZERO
    total_savings_inr: Decimal = ZERO
    combinations_evaluated: int = 0
    bounded_combination_limit: int = MAX_COMBINATIONS_EVALUATED
    guardrail_max_discount_inr: Decimal = ZERO
    guardrail_notes: list[str] = Field(default_factory=list)


class CouponOptimizationEngine:
    """Deterministic bounded coupon evaluator & optimizer with Growth margin guardrails."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _eligible_lines_for_coupon(
        self,
        coupon: Coupon,
        lines: list[PricedCartLine],
    ) -> tuple[list[PricedCartLine], str | None, str | None]:
        matched = list(lines)

        if coupon.merchant_id is not None:
            matched = [ln for ln in matched if ln.merchant_id == coupon.merchant_id]
            if not matched:
                return (
                    [],
                    "COUPON_MERCHANT_MISMATCH",
                    f"Coupon '{coupon.code}' applies only to a merchant not present in your cart.",
                )

        if coupon.product_id is not None:
            matched = [ln for ln in matched if ln.product_id == coupon.product_id]
            if not matched:
                return (
                    [],
                    "COUPON_PRODUCT_MISMATCH",
                    f"Coupon '{coupon.code}' applies to a specific product not in your cart.",
                )

        if coupon.category_slug is not None:
            target_slug = coupon.category_slug.strip().lower()
            matched = [
                ln for ln in matched if (ln.category_slug or "").strip().lower() == target_slug
            ]
            if not matched:
                return (
                    [],
                    "COUPON_CATEGORY_MISMATCH",
                    f"Coupon '{coupon.code}' requires items in category '{coupon.category_slug}'.",
                )

        return matched, None, None

    def _compute_single_discount(
        self,
        coupon: Coupon,
        eligible_base: Decimal,
    ) -> Decimal:
        if eligible_base <= ZERO:
            return ZERO
        if coupon.discount_type == "PERCENTAGE":
            raw = quantize_inr(eligible_base * (coupon.discount_value / Decimal("100")))
            if coupon.max_discount_amount is not None:
                raw = min(raw, quantize_inr(coupon.max_discount_amount))
            return quantize_inr(min(raw, eligible_base))
        return quantize_inr(min(quantize_inr(coupon.discount_value), eligible_base))

    def _split_funding(
        self,
        coupon: Coupon,
        discount_inr: Decimal,
    ) -> tuple[Decimal, Decimal]:
        if coupon.funding_source == "MERCHANT":
            pct = Decimal("100.00")
        elif coupon.funding_source == "PLATFORM":
            pct = ZERO
        else:
            pct = coupon.merchant_funding_pct
        merch_amt = quantize_inr(discount_inr * (pct / Decimal("100")))
        plat_amt = quantize_inr(max(discount_inr - merch_amt, ZERO))
        return plat_amt, merch_amt

    def _is_valid_stack(self, combo: tuple[Coupon, ...]) -> bool:
        if len(combo) <= 1:
            return True
        seen_groups: set[str] = set()
        for c in combo:
            if not c.is_stackable:
                return False
            if c.stack_group:
                if c.stack_group in seen_groups:
                    return False
                seen_groups.add(c.stack_group)
        return True

    def _evaluate_combination(
        self,
        combo: tuple[Coupon, ...],
        lines: list[PricedCartLine],
        subtotal_inr: Decimal,
        max_guardrail_discount_inr: Decimal,
    ) -> tuple[
        list[EvaluatedCouponItem],
        dict[uuid.UUID, tuple[Decimal, Decimal, Decimal, list[str]]],
        Decimal,
        bool,
    ]:
        # Deterministic ordering: PRODUCT -> MERCHANT -> CART, then code
        scope_rank = {"PRODUCT": 0, "MERCHANT": 1, "CART": 2}
        ordered = sorted(combo, key=lambda c: (scope_rank.get(c.scope, 2), c.code))

        remaining_by_item: dict[uuid.UUID, Decimal] = {
            ln.cart_item_id: quantize_inr(ln.line_total_inr) for ln in lines
        }
        merchant_totals: dict[uuid.UUID, list[Decimal | list[str]]] = {}
        for ln in lines:
            if ln.merchant_id not in merchant_totals:
                merchant_totals[ln.merchant_id] = [ZERO, ZERO, ZERO, []]

        evaluated: list[EvaluatedCouponItem] = []
        total_discount = ZERO

        for coupon in ordered:
            matched_lines, _, _ = self._eligible_lines_for_coupon(coupon, lines)
            eligible_base = quantize_inr(
                sum((remaining_by_item[ln.cart_item_id] for ln in matched_lines), ZERO)
            )
            if eligible_base < coupon.min_order_amount or eligible_base <= ZERO:
                return [], {}, ZERO, False

            disc = self._compute_single_discount(coupon, eligible_base)
            if disc <= ZERO:
                continue

            if total_discount + disc > max_guardrail_discount_inr:
                return [], {}, ZERO, False

            plat_amt, merch_amt = self._split_funding(coupon, disc)
            total_discount = quantize_inr(total_discount + disc)

            weights = [remaining_by_item[ln.cart_item_id] for ln in matched_lines]
            per_line_disc = allocate_amount_proportionally(disc, weights)
            per_line_plat = allocate_amount_proportionally(plat_amt, weights)
            per_line_merch = allocate_amount_proportionally(merch_amt, weights)

            for ln, d_amt, p_amt, m_amt in zip(
                matched_lines, per_line_disc, per_line_plat, per_line_merch, strict=True
            ):
                remaining_by_item[ln.cart_item_id] = quantize_inr(
                    max(remaining_by_item[ln.cart_item_id] - d_amt, ZERO)
                )
                bucket = merchant_totals[ln.merchant_id]
                bucket[0] = quantize_inr(bucket[0] + d_amt)  # type: ignore[operator]
                bucket[1] = quantize_inr(bucket[1] + p_amt)  # type: ignore[operator]
                bucket[2] = quantize_inr(bucket[2] + m_amt)  # type: ignore[operator]
                codes_list: list[str] = bucket[3]  # type: ignore[assignment]
                if d_amt > ZERO and coupon.code not in codes_list:
                    codes_list.append(coupon.code)

            evaluated.append(
                EvaluatedCouponItem(
                    coupon_id=coupon.id,
                    code=coupon.code,
                    description=coupon.description,
                    scope=coupon.scope,
                    merchant_id=coupon.merchant_id,
                    category_slug=coupon.category_slug,
                    discount_type=coupon.discount_type,
                    discount_value=quantize_inr(coupon.discount_value),
                    discount_inr=disc,
                    funding_source=coupon.funding_source,
                    platform_funded_inr=plat_amt,
                    merchant_funded_inr=merch_amt,
                    is_stackable=coupon.is_stackable,
                    stack_group=coupon.stack_group,
                    explanation=(
                        f"Saved INR {disc} ({coupon.funding_source} funded: "
                        f"platform INR {plat_amt}, merchant INR {merch_amt})."
                    ),
                )
            )

        if total_discount > subtotal_inr:
            return [], {}, ZERO, False

        typed_merch: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal, list[str]]] = {
            mid: (vals[0], vals[1], vals[2], vals[3])  # type: ignore[misc]
            for mid, vals in merchant_totals.items()
        }
        return evaluated, typed_merch, total_discount, True

    async def evaluate_and_optimize(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        lines: list[PricedCartLine],
        delivery_charge_inr: Decimal,
        requested_codes: list[str] | None = None,
        auto_optimize: bool = True,
        now: datetime | None = None,
    ) -> CouponOptimizationResult:
        """Evaluate all requested/active coupons and select the valid lowest-payable combination."""
        current_time = now or utc_now()
        subtotal_inr = quantize_inr(sum((ln.line_total_inr for ln in lines), ZERO))
        delivery_inr = quantize_inr(delivery_charge_inr)
        original_payable = quantize_inr(subtotal_inr + delivery_inr)

        # Step 7 Growth Agent deterministic financial guardrail caps
        max_order_disc_inr = quantize_inr(
            Decimal(str(self._settings.growth_max_discount_per_order_inr))
        )
        min_margin_pct = Decimal(str(self._settings.growth_min_contribution_margin_pct))
        margin_cap_inr = quantize_inr(
            subtotal_inr * (max(Decimal("100") - min_margin_pct, ZERO) / Decimal("100"))
        )
        guardrail_max_disc = min(max_order_disc_inr, margin_cap_inr)
        guardrail_notes = [
            (
                f"Growth margin guardrail active: combined discount capped at "
                f"INR {guardrail_max_disc} (max INR {max_order_disc_inr}/order, "
                f"min {min_margin_pct}% contribution margin)."
            )
        ]

        if subtotal_inr <= ZERO or not lines:
            return CouponOptimizationResult(
                subtotal_inr=subtotal_inr,
                delivery_charge_inr=delivery_inr,
                original_payable_inr=original_payable,
                optimized_payable_inr=original_payable,
                guardrail_max_discount_inr=guardrail_max_disc,
                guardrail_notes=guardrail_notes,
            )

        normalized_requested = [
            c.strip().upper() for c in (requested_codes or []) if c and c.strip()
        ]

        if auto_optimize:
            stmt = select(Coupon).order_by(Coupon.code.asc())
        elif normalized_requested:
            stmt = select(Coupon).where(Coupon.code.in_(normalized_requested)).order_by(Coupon.code)
        else:
            return CouponOptimizationResult(
                subtotal_inr=subtotal_inr,
                delivery_charge_inr=delivery_inr,
                original_payable_inr=original_payable,
                optimized_payable_inr=original_payable,
                guardrail_max_discount_inr=guardrail_max_disc,
                guardrail_notes=guardrail_notes,
            )

        db_coupons = list((await session.execute(stmt)).scalars().all())
        coupons_by_code = {c.code.upper(): c for c in db_coupons}

        rejected: list[RejectedCouponItem] = []
        for req_code in normalized_requested:
            if req_code not in coupons_by_code:
                rejected.append(
                    RejectedCouponItem(
                        code=req_code,
                        reason_code="INVALID_COUPON",
                        reason_message=f"Coupon '{req_code}' does not exist.",
                    )
                )

        # Load per-user redemption counts in one query
        coupon_ids = [c.id for c in db_coupons]
        user_usage_map: dict[uuid.UUID, int] = {}
        if coupon_ids:
            usage_rows = (
                await session.execute(
                    select(CouponRedemption.coupon_id, func.count(CouponRedemption.id))
                    .where(
                        CouponRedemption.user_id == user_id,
                        CouponRedemption.coupon_id.in_(coupon_ids),
                    )
                    .group_by(CouponRedemption.coupon_id)
                )
            ).all()
            user_usage_map = {row[0]: int(row[1]) for row in usage_rows}

        # Filter coupons into individually eligible vs rejected
        eligible_coupons_orm: list[Coupon] = []
        eligible_summaries: list[EvaluatedCouponItem] = []

        for coupon in db_coupons:
            if not coupon.is_active:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_INACTIVE",
                        reason_message=f"Coupon '{coupon.code}' is inactive.",
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue
            if coupon.valid_from > current_time:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_NOT_STARTED",
                        reason_message=f"Coupon '{coupon.code}' is not active yet.",
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue
            if coupon.valid_until is not None and coupon.valid_until < current_time:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_EXPIRED",
                        reason_message=f"Coupon '{coupon.code}' has expired.",
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue
            if coupon.usage_limit is not None and coupon.used_count >= coupon.usage_limit:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_EXHAUSTED",
                        reason_message=f"Coupon '{coupon.code}' global redemption limit reached.",
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue
            user_used = user_usage_map.get(coupon.id, 0)
            if coupon.per_user_limit is not None and user_used >= coupon.per_user_limit:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_USER_LIMIT_REACHED",
                        reason_message=(
                            f"You have already used '{coupon.code}' "
                            f"{user_used}/{coupon.per_user_limit} times."
                        ),
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue

            matched_lines, err_code, err_msg = self._eligible_lines_for_coupon(coupon, lines)
            if err_code is not None:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code=err_code,
                        reason_message=err_msg or "Coupon scope mismatch.",
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue

            eligible_base = quantize_inr(sum((ln.line_total_inr for ln in matched_lines), ZERO))
            if eligible_base < coupon.min_order_amount:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_MIN_ORDER_NOT_MET",
                        reason_message=(
                            f"Requires minimum eligible subtotal of INR {coupon.min_order_amount} "
                            f"(current INR {eligible_base})."
                        ),
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue

            single_disc = self._compute_single_discount(coupon, eligible_base)
            if single_disc > guardrail_max_disc:
                rejected.append(
                    RejectedCouponItem(
                        code=coupon.code,
                        reason_code="COUPON_MARGIN_GUARDRAIL_EXCEEDED",
                        reason_message=(
                            f"Discount INR {single_disc} exceeds Growth margin guardrail cap "
                            f"of INR {guardrail_max_disc}."
                        ),
                        scope=coupon.scope,
                        merchant_id=coupon.merchant_id,
                    )
                )
                continue

            plat_amt, merch_amt = self._split_funding(coupon, single_disc)
            eligible_coupons_orm.append(coupon)
            eligible_summaries.append(
                EvaluatedCouponItem(
                    coupon_id=coupon.id,
                    code=coupon.code,
                    description=coupon.description,
                    scope=coupon.scope,
                    merchant_id=coupon.merchant_id,
                    category_slug=coupon.category_slug,
                    discount_type=coupon.discount_type,
                    discount_value=quantize_inr(coupon.discount_value),
                    discount_inr=single_disc,
                    funding_source=coupon.funding_source,
                    platform_funded_inr=plat_amt,
                    merchant_funded_inr=merch_amt,
                    is_stackable=coupon.is_stackable,
                    stack_group=coupon.stack_group,
                    explanation=(
                        f"Eligible for INR {single_disc} savings ({coupon.funding_source})."
                    ),
                )
            )

        # Bound candidates to top MAX_CANDIDATE_COUPONS by standalone savings
        ranked_candidates = sorted(
            zip(eligible_coupons_orm, eligible_summaries, strict=True),
            key=lambda pair: (-pair[1].discount_inr, pair[0].code),
        )[:MAX_CANDIDATE_COUPONS]
        candidates = [pair[0] for pair in ranked_candidates]

        # When caller explicitly requested codes with auto_optimize=False, validate that stack
        best_eval: list[EvaluatedCouponItem] = []
        best_merch: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal, list[str]]] = {}
        best_discount = ZERO
        combinations_evaluated = 0

        if not auto_optimize and normalized_requested:
            req_eligible = [c for c in candidates if c.code in normalized_requested]
            if len(req_eligible) > 1 and not self._is_valid_stack(tuple(req_eligible)):
                # Mark incompatible requested coupons explicitly
                for c in req_eligible:
                    rejected.append(
                        RejectedCouponItem(
                            code=c.code,
                            reason_code="COUPON_NOT_STACKABLE",
                            reason_message=(
                                f"Coupon '{c.code}' cannot be stacked with the other requested "
                                "coupons."
                            ),
                            scope=c.scope,
                            merchant_id=c.merchant_id,
                        )
                    )
            elif req_eligible:
                combinations_evaluated = 1
                ev, m_alloc, disc, ok = self._evaluate_combination(
                    tuple(req_eligible), lines, subtotal_inr, guardrail_max_disc
                )
                if ok:
                    best_eval, best_merch, best_discount = ev, m_alloc, disc
                else:
                    for c in req_eligible:
                        rejected.append(
                            RejectedCouponItem(
                                code=c.code,
                                reason_code="COUPON_MARGIN_GUARDRAIL_EXCEEDED",
                                reason_message=(
                                    "Combined requested coupons exceed margin guardrail cap."
                                ),
                                scope=c.scope,
                                merchant_id=c.merchant_id,
                            )
                        )
        else:
            # Bounded exhaustive search across size 1..MAX_STACK_SIZE
            best_key: tuple[Decimal, int, tuple[str, ...]] = (original_payable, 0, ())
            for stack_size in range(1, min(MAX_STACK_SIZE, len(candidates)) + 1):
                for combo in combinations(candidates, stack_size):
                    if combinations_evaluated >= MAX_COMBINATIONS_EVALUATED:
                        break
                    if not self._is_valid_stack(combo):
                        continue
                    combinations_evaluated += 1
                    ev, m_alloc, disc, ok = self._evaluate_combination(
                        combo, lines, subtotal_inr, guardrail_max_disc
                    )
                    if not ok or disc <= ZERO:
                        continue
                    candidate_payable = quantize_inr(max(original_payable - disc, ZERO))
                    candidate_key = (
                        candidate_payable,
                        len(ev),
                        tuple(sorted(item.code for item in ev)),
                    )
                    if candidate_key < best_key:
                        best_key = candidate_key
                        best_eval = ev
                        best_merch = m_alloc
                        best_discount = disc

            # Add rejection note for any requested code that was outranked or incompatible
            selected_codes = {item.code for item in best_eval}
            for req_code in normalized_requested:
                if req_code in selected_codes:
                    continue
                if any(r.code == req_code for r in rejected):
                    continue
                c_obj = coupons_by_code.get(req_code)
                if c_obj is not None:
                    rejected.append(
                        RejectedCouponItem(
                            code=req_code,
                            reason_code="COUPON_NOT_OPTIMAL_OR_INCOMPATIBLE",
                            reason_message=(
                                f"Coupon '{req_code}' was not selected because another valid "
                                "coupon combination yields a lower final payable amount or "
                                "conflicts with its stack group."
                            ),
                            scope=c_obj.scope,
                            merchant_id=c_obj.merchant_id,
                        )
                    )

        total_plat = quantize_inr(sum((i.platform_funded_inr for i in best_eval), ZERO))
        total_merch = quantize_inr(sum((i.merchant_funded_inr for i in best_eval), ZERO))
        optimized_payable = quantize_inr(max(original_payable - best_discount, ZERO))

        allocations = [
            MerchantDiscountAllocation(
                merchant_id=mid,
                discount_inr=vals[0],
                platform_funded_inr=vals[1],
                merchant_funded_inr=vals[2],
                applied_coupon_codes=vals[3],
            )
            for mid, vals in best_merch.items()
        ]

        return CouponOptimizationResult(
            currency="INR",
            selected_coupons=best_eval,
            eligible_coupons=eligible_summaries,
            rejected_coupons=rejected,
            merchant_allocations=allocations,
            total_discount_inr=best_discount,
            total_platform_funded_inr=total_plat,
            total_merchant_funded_inr=total_merch,
            subtotal_inr=subtotal_inr,
            delivery_charge_inr=delivery_inr,
            original_payable_inr=original_payable,
            optimized_payable_inr=optimized_payable,
            total_savings_inr=best_discount,
            combinations_evaluated=combinations_evaluated,
            bounded_combination_limit=MAX_COMBINATIONS_EVALUATED,
            guardrail_max_discount_inr=guardrail_max_disc,
            guardrail_notes=guardrail_notes,
        )
