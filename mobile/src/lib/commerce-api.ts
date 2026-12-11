import { apiFetch } from "@/lib/api-client";
import type { IndicLanguageCode } from "@/lib/indic-locales";
import type {
  AgentChatResponse,
  CatalogCategoryItem,
  CatalogSearchResponse,
  CheckoutSessionResponse,
  CheckoutValidationResponse,
  CouponOptimizationResult,
  OrderSummary,
  OrderTrackingResponse,
  PaymentProviderId,
  PaymentProvidersListResponse,
  PaymentReceiptResponse,
  ProductIntelligenceDetail,
  ProductPriceHistoryResponse,
  ProviderWebhookResponse,
  UpiAppChoice,
  UpiPaymentInitiationResponse,
  UpiRefundRead,
  UpiReturnResponse,
  UserDetailResponse,
  UserPreferenceRecord,
  VisualSearchResponse,
  VoiceTurnResponse,
  WatchRuleRead,
} from "@/types/api";

// ---------------------------------------------------------------------------
// Health & Users / Preferences / Consents
// ---------------------------------------------------------------------------

export async function checkBackendHealth(): Promise<{
  status: string;
  aws_region: string;
}> {
  return apiFetch("/health/live", { timeoutMs: 5000 });
}

export async function demoLogin(userId: string): Promise<{
  access_token: string;
  token_type: string;
  expires_in: number;
  auth_mode: string;
  is_demo_auth: boolean;
  user: UserDetailResponse;
}> {
  return apiFetch("/api/v1/auth/demo-login", {
    method: "POST",
    body: JSON.stringify({ user_id: userId, channel: "mobile" }),
  });
}

export async function logoutDemoSession(): Promise<void> {
  await apiFetch("/api/v1/auth/logout", { method: "POST" });
}

export async function deleteUserAccount(userId: string): Promise<{ status: string; user_id: string }> {
  return apiFetch(`/api/v1/users/${userId}`, { method: "DELETE" });
}

export async function fetchUsers(): Promise<UserDetailResponse[]> {
  return apiFetch<UserDetailResponse[]>("/api/v1/users?limit=10");
}

export async function fetchUserDetail(
  userId: string
): Promise<UserDetailResponse> {
  return apiFetch<UserDetailResponse>(`/api/v1/users/${userId}`);
}

export async function updateUserPreferences(
  userId: string,
  payload: {
    preferred_language?: string;
    clothing_sizes?: Record<string, string>;
    shoe_size?: string | null;
    preferred_brands?: string[];
    preferred_categories?: string[];
    budget_max_inr?: string | null;
  }
): Promise<UserPreferenceRecord> {
  return apiFetch<UserPreferenceRecord>(`/api/v1/users/${userId}/preferences`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function setVoiceConsent(payload: {
  user_id: string;
  granted: boolean;
  source_channel?: string;
}): Promise<{ user_id: string; consent_type: string; granted: boolean }> {
  return apiFetch("/api/v1/voice/consent", {
    method: "POST",
    body: JSON.stringify({
      source_channel: "MOBILE_APP",
      ...payload,
    }),
  });
}

export async function setWatchdogWhatsappConsent(payload: {
  user_id: string;
  granted: boolean;
}): Promise<{ user_id: string; consent_type: string; granted: boolean }> {
  return apiFetch("/api/v1/watchdog/consent/whatsapp", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// Conversational Shopping, Voice (9 Indic Locales) & Visual Search
// ---------------------------------------------------------------------------

export async function sendChatMessage(payload: {
  user_id: string;
  session_id: string;
  message: string;
  language: IndicLanguageCode;
}): Promise<AgentChatResponse> {
  return apiFetch<AgentChatResponse>("/api/v1/agents/chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function submitVoiceTurn(payload: {
  user_id: string;
  session_id: string;
  language: IndicLanguageCode;
  audio_base64?: string;
  mime_type?: string;
  duration_seconds?: number;
  demo_utterance?: string;
  require_tts?: boolean;
}): Promise<VoiceTurnResponse> {
  return apiFetch<VoiceTurnResponse>("/api/v1/voice/turn", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function runVisualSearch(payload: {
  user_id: string;
  session_id?: string;
  image_base64: string;
  mime_type: string;
  filename?: string;
  user_hint?: string;
  limit?: number;
}): Promise<VisualSearchResponse> {
  return apiFetch<VisualSearchResponse>("/api/v1/multimodal/visual-search", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// Catalog Discovery, Product Detail & Comparison
// ---------------------------------------------------------------------------

export async function searchCatalog(params: {
  q?: string;
  category?: string;
  max_price?: string;
  in_stock?: boolean;
  sort_by?: "relevance" | "price_asc" | "price_desc" | "rating" | "popularity";
  limit?: number;
}): Promise<CatalogSearchResponse> {
  const qs = new URLSearchParams();
  if (params.q?.trim()) qs.set("q", params.q.trim());
  if (params.category?.trim()) qs.set("category", params.category.trim());
  if (params.max_price?.trim()) qs.set("max_price", params.max_price.trim());
  if (params.in_stock) qs.set("in_stock", "true");
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  qs.set("limit", String(params.limit ?? 20));
  return apiFetch<CatalogSearchResponse>(`/api/v1/catalog/search?${qs.toString()}`);
}

export async function fetchCategories(): Promise<CatalogCategoryItem[]> {
  return apiFetch<CatalogCategoryItem[]>("/api/v1/catalog/categories");
}

export async function fetchProductDetail(
  productId: string
): Promise<ProductIntelligenceDetail> {
  return apiFetch<ProductIntelligenceDetail>(
    `/api/v1/catalog/products/${productId}`
  );
}

// ---------------------------------------------------------------------------
// Universal Cart & Coupon Optimization
// ---------------------------------------------------------------------------

export async function addCartItem(payload: {
  user_id: string;
  merchant_id: string;
  product_variant_id: string;
  quantity: number;
}): Promise<unknown> {
  return apiFetch("/api/v1/cart/items", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateCartQuantity(
  itemId: string,
  payload: { user_id: string; quantity: number; expected_cart_version?: number }
): Promise<unknown> {
  return apiFetch(`/api/v1/cart/items/${itemId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteCartItem(
  itemId: string,
  userId: string
): Promise<unknown> {
  return apiFetch(
    `/api/v1/cart/items/${itemId}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" }
  );
}

export async function refreshCartPrices(userId: string): Promise<unknown> {
  return apiFetch(`/api/v1/cart/${userId}/refresh-prices`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export async function optimizeCoupons(
  userId: string,
  couponCodes?: string[]
): Promise<CouponOptimizationResult> {
  return apiFetch<CouponOptimizationResult>(
    `/api/v1/cart/${userId}/coupons/optimize`,
    {
      method: "POST",
      body: JSON.stringify({
        coupon_codes: couponCodes ?? [],
        auto_optimize: true,
      }),
    }
  );
}

// ---------------------------------------------------------------------------
// Deterministic Checkout & Native UPI Payment Engine (Steps 5, 9, 12)
// ---------------------------------------------------------------------------

export async function validateCheckout(payload: {
  user_id: string;
  coupon_codes?: string[];
  auto_optimize_coupons?: boolean;
}): Promise<CheckoutValidationResponse> {
  return apiFetch<CheckoutValidationResponse>("/api/v1/checkout/validate", {
    method: "POST",
    body: JSON.stringify({
      user_id: payload.user_id,
      coupon_codes:
        payload.coupon_codes && payload.coupon_codes.length > 0
          ? payload.coupon_codes
          : null,
      auto_optimize_coupons: payload.auto_optimize_coupons ?? true,
    }),
  });
}

export async function createCheckoutSession(payload: {
  user_id: string;
  coupon_codes?: string[];
  auto_optimize_coupons?: boolean;
  idempotency_key: string;
}): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>("/api/v1/checkout/sessions", {
    method: "POST",
    body: JSON.stringify({
      user_id: payload.user_id,
      coupon_codes:
        payload.coupon_codes && payload.coupon_codes.length > 0
          ? payload.coupon_codes
          : null,
      auto_optimize_coupons: payload.auto_optimize_coupons ?? true,
      idempotency_key: payload.idempotency_key,
    }),
  });
}

export async function cancelCheckoutSession(
  checkoutId: string,
  userId: string
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(
    `/api/v1/checkout/sessions/${checkoutId}/cancel`,
    {
      method: "POST",
      body: JSON.stringify({ user_id: userId, reason: "Cancelled by shopper" }),
    }
  );
}

export async function fetchPaymentProviders(): Promise<PaymentProvidersListResponse> {
  return apiFetch<PaymentProvidersListResponse>("/api/v1/payments/providers");
}

export async function initiateUpiIntent(payload: {
  user_id: string;
  checkout_id: string;
  idempotency_key: string;
  provider?: PaymentProviderId;
  upi_app?: UpiAppChoice;
  expected_amount_inr?: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
  return_url?: string;
}): Promise<UpiPaymentInitiationResponse> {
  return apiFetch<UpiPaymentInitiationResponse>("/api/v1/payments/upi/intent", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function initiateUpiCollect(payload: {
  user_id: string;
  checkout_id: string;
  vpa: string;
  idempotency_key: string;
  provider?: PaymentProviderId;
  expected_amount_inr?: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
}): Promise<UpiPaymentInitiationResponse> {
  return apiFetch<UpiPaymentInitiationResponse>(
    "/api/v1/payments/upi/collect",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function verifyUpiReturn(
  paymentReference: string,
  userId: string,
  clientReportedStatus: "SUCCESS" | "PENDING" | "FAILED" | "CANCELLED" = "SUCCESS"
): Promise<UpiReturnResponse> {
  return apiFetch<UpiReturnResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}/return`,
    {
      method: "POST",
      body: JSON.stringify({
        user_id: userId,
        client_reported_status: clientReportedStatus,
      }),
    }
  );
}

export async function fetchUpiReceipt(
  paymentReference: string,
  userId: string
): Promise<PaymentReceiptResponse> {
  return apiFetch<PaymentReceiptResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}?user_id=${encodeURIComponent(userId)}`
  );
}

export async function triggerSandboxUpiWebhook(payload: {
  payment_reference: string;
  user_id: string;
  event_type:
    | "payment.pending"
    | "payment.captured"
    | "payment.failed"
    | "payment.expired"
    | "refund.succeeded";
  event_id?: string;
  provider_refund_id?: string;
}): Promise<ProviderWebhookResponse> {
  const qs = new URLSearchParams({
    user_id: payload.user_id,
    event_type: payload.event_type,
  });
  if (payload.event_id) qs.set("event_id", payload.event_id);
  if (payload.provider_refund_id)
    qs.set("provider_refund_id", payload.provider_refund_id);
  return apiFetch<ProviderWebhookResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(payload.payment_reference)}/simulate-webhook?${qs.toString()}`,
    { method: "POST" }
  );
}

export async function initiateUpiRefund(
  paymentReference: string,
  payload: {
    user_id: string;
    amount_inr?: string;
    reason: string;
    idempotency_key: string;
  }
): Promise<UpiRefundRead> {
  return apiFetch<UpiRefundRead>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}/refunds`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

// ---------------------------------------------------------------------------
// Orders, Tracking, Cancellation, Returns & Refunds (Step 6)
// ---------------------------------------------------------------------------

export async function fetchOrders(
  userId: string
): Promise<{ total: number; orders: OrderSummary[] }> {
  return apiFetch(
    `/api/v1/orders?user_id=${encodeURIComponent(userId)}`
  );
}

export async function fetchOrderTracking(
  orderId: string,
  userId: string
): Promise<OrderTrackingResponse> {
  return apiFetch<OrderTrackingResponse>(
    `/api/v1/orders/${orderId}/tracking?user_id=${encodeURIComponent(userId)}`
  );
}

export async function cancelOrder(
  orderId: string,
  payload: { user_id: string; reason: string; idempotency_key: string }
): Promise<{ order_status: string; refundable_amount: string }> {
  return apiFetch(`/api/v1/orders/${orderId}/cancel`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function requestReturn(
  orderId: string,
  payload: {
    user_id: string;
    return_type: "RETURN" | "EXCHANGE";
    reason_code: string;
    reason_details: string;
    idempotency_key: string;
  }
): Promise<{ id: string; return_number: string; status: string }> {
  return apiFetch(`/api/v1/orders/${orderId}/returns`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function requestOrderRefund(
  orderId: string,
  payload: { user_id: string; reason: string; idempotency_key: string }
): Promise<{ id: string; status: string; amount: string }> {
  return apiFetch(`/api/v1/orders/${orderId}/refunds`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// Price-Drop & Restock Watchlist (Step 10)
// ---------------------------------------------------------------------------

export async function fetchWatchRules(
  userId: string
): Promise<WatchRuleRead[]> {
  return apiFetch<WatchRuleRead[]>(
    `/api/v1/watchdog/rules?user_id=${encodeURIComponent(userId)}`
  );
}

export async function createWatchRule(payload: {
  user_id: string;
  product_id: string;
  product_variant_id?: string | null;
  merchant_id?: string | null;
  rule_type: "PRICE_DROP" | "RESTOCK" | "BOTH";
  target_price?: string | null;
  notification_channels?: ("IN_APP" | "WHATSAPP")[];
}): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>("/api/v1/watchdog/rules", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function pauseWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(
    `/api/v1/watchdog/rules/${ruleId}/pause?user_id=${encodeURIComponent(userId)}`,
    { method: "POST" }
  );
}

export async function resumeWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(
    `/api/v1/watchdog/rules/${ruleId}/resume?user_id=${encodeURIComponent(userId)}`,
    { method: "POST" }
  );
}

export async function deleteWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(
    `/api/v1/watchdog/rules/${ruleId}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" }
  );
}

export async function fetchPriceHistory(
  productId: string
): Promise<ProductPriceHistoryResponse> {
  return apiFetch<ProductPriceHistoryResponse>(
    `/api/v1/watchdog/products/${productId}/price-history`
  );
}
