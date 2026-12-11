# Shipping, GST & Delivery Calculation

Implemented in `backend/app/modules/guardrail_cart_ledger/pricing_shipping_gst.py` with zero floating-point arithmetic (`Decimal`, `ROUND_HALF_UP`, INR ₹0.01).

## 1. Indian GST Breakdown (Inclusive & Exclusive)

- **Validation**: `gst_rate_pct` must be present and within `[0.00, 28.00]`. Missing or out-of-range tax metadata produces a blocking `MISSING_TAX_CONFIGURATION` validation error rather than fabricating a rate.
- **GST-Inclusive Pricing** (`ProductPrice.gst_inclusive = True`):
  - `gross = quantize_inr(unit_price * quantity)`
  - `taxable = quantize_inr(gross / (1 + gst_rate_pct / 100))`
  - `gst_amount = quantize_inr(gross - taxable)`
  - `line_total = gross`
- **GST-Exclusive Pricing** (`ProductPrice.gst_inclusive = False`):
  - `taxable = quantize_inr(unit_price * quantity)`
  - `gst_amount = quantize_inr(taxable * (gst_rate_pct / 100))`
  - `line_total = quantize_inr(taxable + gst_amount)`
- **CGST / SGST Split**: `cgst = quantize_inr(gst_amount / 2)`, `sgst = quantize_inr(gst_amount - cgst)` so `cgst + sgst == gst_amount` down to the exact paisa.

## 2. Merchant-Specific Shipping & Delivery Estimates

- Shipping policies come exclusively from `merchant_settings` (`free_delivery_threshold_inr`, `standard_delivery_charge_inr`, `return_window_days`).
- **No Fabricated Shipping**: If a merchant lacks a `MerchantSetting` record, `calculate_merchant_shipping` returns `MISSING_SHIPPING_CONFIGURATION` (blocking checkout validation) instead of inventing a charge.
- **Free Shipping Threshold**: `shipping = 0.00` when `merchant_subtotal >= free_delivery_threshold_inr`; otherwise `shipping = standard_delivery_charge_inr`, along with exact `amount_to_free_delivery_inr`.
- **Estimates Only**: Delivery windows (e.g., `"Estimated 2–4 business days (not guaranteed)"`) carry `is_delivery_estimate = True` and are never presented as guaranteed delivery dates.
