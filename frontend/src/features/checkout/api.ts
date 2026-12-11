import { apiFetch } from "@/lib/api-client";
import type {
  CheckoutSessionResponse,
  CheckoutValidationResponse,
  CouponOptimizationResult,
  MerchantFulfillmentGroupRead,
  SandboxWebhookResponse,
} from "@/types/api";

export async function validateCheckoutCart(payload: {
  user_id: string;
  coupon_code?: string | null;
  coupon_codes?: string[] | null;
  auto_optimize_coupons?: boolean;
  strict_price_lock?: boolean;
}): Promise<CheckoutValidationResponse> {
  return apiFetch<CheckoutValidationResponse>("/api/v1/checkout/validate", {
    method: "POST",
    body: JSON.stringify({
      user_id: payload.user_id,
      coupon_code: payload.coupon_code || null,
      coupon_codes:
        payload.coupon_codes && payload.coupon_codes.length > 0
          ? payload.coupon_codes
          : null,
      auto_optimize_coupons: payload.auto_optimize_coupons ?? false,
      strict_price_lock: payload.strict_price_lock ?? false,
    }),
  });
}

export async function updateCartItemQuantity(
  itemId: string,
  payload: {
    user_id: string;
    quantity: number;
    expected_cart_version?: number;
    idempotency_key?: string;
  }
): Promise<unknown> {
  return apiFetch(`/api/v1/cart/items/${itemId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function removeCartItem(
  itemId: string,
  params: { user_id: string; expected_cart_version?: number; idempotency_key?: string }
): Promise<unknown> {
  const qs = new URLSearchParams({ user_id: params.user_id });
  if (params.expected_cart_version !== undefined) {
    qs.set("expected_cart_version", String(params.expected_cart_version));
  }
  if (params.idempotency_key) {
    qs.set("idempotency_key", params.idempotency_key);
  }
  return apiFetch(`/api/v1/cart/items/${itemId}?${qs.toString()}`, {
    method: "DELETE",
  });
}

export async function refreshCartPrices(
  userId: string,
  expectedCartVersion?: number
): Promise<unknown> {
  return apiFetch(`/api/v1/cart/${userId}/refresh-prices`, {
    method: "POST",
    body: JSON.stringify({ expected_cart_version: expectedCartVersion ?? null }),
  });
}

export async function optimizeCartCoupons(
  userId: string,
  payload: { coupon_codes?: string[]; auto_optimize?: boolean }
): Promise<CouponOptimizationResult> {
  return apiFetch<CouponOptimizationResult>(
    `/api/v1/cart/${userId}/coupons/optimize`,
    {
      method: "POST",
      body: JSON.stringify({
        coupon_codes: payload.coupon_codes ?? [],
        auto_optimize: payload.auto_optimize ?? true,
      }),
    }
  );
}

export async function applyCartCoupons(
  userId: string,
  payload: {
    coupon_codes?: string[];
    auto_optimize?: boolean;
    expected_cart_version?: number;
    idempotency_key?: string;
  }
): Promise<unknown> {
  return apiFetch(`/api/v1/cart/${userId}/coupons/apply`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchOrderFulfillmentGroups(
  orderId: string,
  userId: string
): Promise<MerchantFulfillmentGroupRead[]> {
  return apiFetch<MerchantFulfillmentGroupRead[]>(
    `/api/v1/orders/${orderId}/fulfillment-groups?user_id=${encodeURIComponent(userId)}`
  );
}

export async function createCheckoutSession(payload: {
  user_id: string;
  coupon_code?: string | null;
  coupon_codes?: string[] | null;
  auto_optimize_coupons?: boolean;
  strict_price_lock?: boolean;
  idempotency_key: string;
}): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>("/api/v1/checkout/sessions", {
    method: "POST",
    body: JSON.stringify({
      user_id: payload.user_id,
      coupon_code: payload.coupon_code || null,
      coupon_codes:
        payload.coupon_codes && payload.coupon_codes.length > 0
          ? payload.coupon_codes
          : null,
      auto_optimize_coupons: payload.auto_optimize_coupons ?? false,
      strict_price_lock: payload.strict_price_lock ?? false,
      idempotency_key: payload.idempotency_key,
    }),
  });
}

export async function fetchCheckoutSession(
  checkoutId: string,
  userId?: string
): Promise<CheckoutSessionResponse> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<CheckoutSessionResponse>(
    `/api/v1/checkout/sessions/${checkoutId}${qs}`
  );
}

export async function confirmCheckoutSession(
  checkoutId: string,
  payload: {
    user_id: string;
    explicit_user_confirmation: boolean;
    confirmation_actor: "USER";
    idempotency_key: string;
    payment_method: "UPI" | "CARD" | "NETBANKING" | "WALLET" | "COD";
    upi_vpa_masked?: string | null;
    simulated_outcome: "SUCCESS" | "PENDING" | "FAILED";
  }
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(
    `/api/v1/checkout/sessions/${checkoutId}/confirm`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function cancelCheckoutSession(
  checkoutId: string,
  payload: {
    user_id: string;
    reason: string;
    idempotency_key: string;
  }
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(
    `/api/v1/checkout/sessions/${checkoutId}/cancel`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function triggerSandboxWebhook(payload: {
  event_id: string;
  event_type: "payment.captured" | "payment.failed" | "payment.pending";
  payment_reference: string;
  failure_reason?: string | null;
}): Promise<SandboxWebhookResponse> {
  return apiFetch<SandboxWebhookResponse>("/api/v1/payments/sandbox/webhooks", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
