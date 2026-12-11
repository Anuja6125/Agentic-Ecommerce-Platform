# Payment Provider Adapters & Capability Discovery

## `PaymentProvider` Protocol (`backend/app/modules/payment_settlement/providers.py`)

All payment adapters conform to a unified `PaymentProvider` protocol exposing:
- `capabilities()` & `health_check()`
- `create_upi_intent(...)` (app-specific deep-link URIs for GPay, PhonePe, Paytm, BHIM, or generic `upi://pay`)
- `create_upi_collect(...)` (VPA syntax validation + expiry window)
- `get_payment_status(...)`
- `compute_webhook_signature(...)` & `verify_webhook_signature(...)`
- `initiate_refund(...)`

## Adapter Matrix & Credential Status

| Provider ID | Adapter Class | Environment Variables | Live/Sandbox Status in Local Env | RuPay CC on UPI | UPI AutoPay |
|---|---|---|---|---|---|
| `local_sandbox` | `LocalSandboxUpiProvider` | None required (default) | **HEALTHY (Local Simulator Only)** | Unsupported | Disabled |
| `razorpay_test` | `RazorpayTestPaymentProvider` | `RAZORPAY_TEST_KEY_ID` (`rzp_test_*`), `RAZORPAY_TEST_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | **UNCONFIGURED** (refuses `rzp_live_*` keys!) | Unsupported in direct API (hosted/tokenized only) | Disabled |
| `cashfree_sandbox` | `CashfreeSandboxPaymentProvider` | `CASHFREE_SANDBOX_APP_ID`, `CASHFREE_SANDBOX_SECRET_KEY`, `CASHFREE_WEBHOOK_SECRET` | **UNCONFIGURED** | Unsupported in direct API (hosted/tokenized only) | Disabled |

## Resilience & Safety

- **Production Key Refusal**: `RazorpayTestPaymentProvider` explicitly rejects any `rzp_live_*` key to guarantee zero real-money execution during Step 12.
- **Bounded Retries & Timeouts**: `PaymentProviderRegistry.execute_with_retry()` wraps transient timeouts (`PAYMENT_PROVIDER_MAX_RETRIES`, default 2) with bounded exponential backoff and surfaces HTTP `504 PAYMENT_PROVIDER_TIMEOUT` or `503 PAYMENT_PROVIDER_UNAVAILABLE` cleanly.
- **RuPay Credit Card on UPI Disclosure**: Disabled across all direct server APIs because raw card numbers/CVV are strictly prohibited; only provider-hosted tokenized flows may be enabled once a verified sandbox merchant account supports it.
