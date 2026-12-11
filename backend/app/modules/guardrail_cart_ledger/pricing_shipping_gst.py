from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domains.merchants.models import Merchant, MerchantSetting

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0.00")

DELIVERY_ESTIMATE_LABELS: dict[str, str] = {
    "ONDC": "Estimated 2–4 business days (not guaranteed)",
    "DIRECT_D2C": "Estimated 2–3 business days (not guaranteed)",
    "SHOPIFY": "Estimated 3–5 business days (not guaranteed)",
    "WOOCOMMERCE": "Estimated 3–5 business days (not guaranteed)",
    "DEMO_MERCHANT": "Estimated 2–4 business days (not guaranteed)",
}


def quantize_inr(value: Decimal) -> Decimal:
    """Deterministic INR rounding (HALF_UP to 2 decimal places)."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class TaxBreakdownResult:
    gst_rate_pct: Decimal
    gst_inclusive: bool
    taxable_amount_inr: Decimal
    gst_amount_inr: Decimal
    cgst_amount_inr: Decimal
    sgst_amount_inr: Decimal
    line_total_inr: Decimal
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class MerchantShippingResult:
    shipping_charge_inr: Decimal
    free_delivery_threshold_inr: Decimal
    amount_to_free_delivery_inr: Decimal
    estimated_delivery_label: str
    return_window_days: int
    is_estimate_only: bool = True
    error_code: str | None = None
    error_message: str | None = None


def calculate_item_gst(
    *,
    unit_price_inr: Decimal,
    quantity: int,
    gst_rate_pct: Decimal | None,
    gst_inclusive: bool,
) -> TaxBreakdownResult:
    """Deterministic Indian GST computation handling both inclusive and exclusive pricing."""
    if gst_rate_pct is None or gst_rate_pct < ZERO or gst_rate_pct > Decimal("28.00"):
        return TaxBreakdownResult(
            gst_rate_pct=ZERO,
            gst_inclusive=gst_inclusive,
            taxable_amount_inr=ZERO,
            gst_amount_inr=ZERO,
            cgst_amount_inr=ZERO,
            sgst_amount_inr=ZERO,
            line_total_inr=ZERO,
            error_code="MISSING_TAX_CONFIGURATION",
            error_message=(
                "Product GST rate metadata is missing or outside Indian GST slabs (0%–28%)."
            ),
        )

    gross = quantize_inr(quantize_inr(unit_price_inr) * quantity)
    if gst_inclusive:
        taxable = quantize_inr(gross / (Decimal("1") + (gst_rate_pct / Decimal("100"))))
        gst_amt = quantize_inr(gross - taxable)
        line_total = gross
    else:
        taxable = gross
        gst_amt = quantize_inr(gross * (gst_rate_pct / Decimal("100")))
        line_total = quantize_inr(gross + gst_amt)

    cgst = quantize_inr(gst_amt / Decimal("2"))
    sgst = quantize_inr(gst_amt - cgst)
    return TaxBreakdownResult(
        gst_rate_pct=quantize_inr(gst_rate_pct),
        gst_inclusive=gst_inclusive,
        taxable_amount_inr=taxable,
        gst_amount_inr=gst_amt,
        cgst_amount_inr=cgst,
        sgst_amount_inr=sgst,
        line_total_inr=line_total,
    )


def calculate_merchant_shipping(
    *,
    merchant: Merchant,
    merchant_setting: MerchantSetting | None,
    merchant_subtotal_inr: Decimal,
) -> MerchantShippingResult:
    """Deterministic merchant shipping calculator; never fabricates missing merchant config."""
    if merchant_setting is None:
        return MerchantShippingResult(
            shipping_charge_inr=ZERO,
            free_delivery_threshold_inr=ZERO,
            amount_to_free_delivery_inr=ZERO,
            estimated_delivery_label="Unavailable — shipping policy not configured",
            return_window_days=0,
            error_code="MISSING_SHIPPING_CONFIGURATION",
            error_message=(
                f"Merchant '{merchant.name}' is missing required shipping configuration; "
                "cannot fabricate delivery charges."
            ),
        )

    free_thresh = quantize_inr(merchant_setting.free_delivery_threshold_inr)
    std_charge = quantize_inr(merchant_setting.standard_delivery_charge_inr)
    subtotal = quantize_inr(merchant_subtotal_inr)

    if subtotal >= free_thresh:
        shipping = ZERO
        remaining = ZERO
    else:
        shipping = std_charge
        remaining = quantize_inr(free_thresh - subtotal)

    eta_label = DELIVERY_ESTIMATE_LABELS.get(
        merchant.integration_type, "Estimated 2–4 business days (not guaranteed)"
    )
    return MerchantShippingResult(
        shipping_charge_inr=shipping,
        free_delivery_threshold_inr=free_thresh,
        amount_to_free_delivery_inr=remaining,
        estimated_delivery_label=eta_label,
        return_window_days=int(merchant_setting.return_window_days),
        is_estimate_only=True,
    )


def allocate_amount_proportionally(
    total_amount: Decimal,
    weights: list[Decimal],
) -> list[Decimal]:
    """Deterministically allocate a Decimal amount across buckets with penny reconciliation."""
    target = quantize_inr(total_amount)
    if not weights or target <= ZERO:
        return [ZERO for _ in weights]

    total_weight = sum(weights, ZERO)
    if total_weight <= ZERO:
        return [ZERO for _ in weights]

    allocated: list[Decimal] = []
    running = ZERO
    last_positive_idx = max(
        (i for i, w in enumerate(weights) if w > ZERO),
        default=len(weights) - 1,
    )
    for idx, weight in enumerate(weights):
        if weight <= ZERO:
            allocated.append(ZERO)
            continue
        if idx == last_positive_idx:
            share = quantize_inr(max(target - running, ZERO))
        else:
            share = quantize_inr((target * weight) / total_weight)
            if running + share > target:
                share = quantize_inr(max(target - running, ZERO))
            running += share
        allocated.append(share)
    return allocated
