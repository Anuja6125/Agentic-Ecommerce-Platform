import type { IndicLanguageCode } from "@/lib/indic-locales";

export interface UserPreferenceRecord {
  id: string;
  user_id: string;
  preferred_language: string;
  clothing_sizes: Record<string, string>;
  shoe_size: string | null;
  preferred_brands: string[];
  preferred_categories: string[];
  budget_min_inr: string | null;
  budget_max_inr: string | null;
}

export interface UserConsentRecord {
  id: string;
  consent_type: string;
  granted: boolean;
  source_channel: string;
  updated_at: string;
}

export interface UserDetailResponse {
  id: string;
  full_name: string;
  email: string;
  phone: string | null;
  preferred_language: string;
  preferences: UserPreferenceRecord | null;
  consents: UserConsentRecord[];
}

export interface CatalogProductItem {
  product_id: string;
  variant_id: string | null;
  merchant_id: string | null;
  merchant_name: string | null;
  merchant_integration_type?: string | null;
  name: string;
  brand: string;
  category: string;
  category_slug?: string;
  variant_name?: string | null;
  average_rating: string;
  review_count: number;
  selling_price: string;
  mrp: string | null;
  currency: string;
  in_stock: boolean;
  available_quantity?: number;
  available_sizes: string[];
  relevance_signals?: Record<string, unknown>;
}

export interface CatalogSearchResponse {
  total: number;
  limit: number;
  offset: number;
  search_metadata?: {
    search_mode?: string;
    fallback_reason?: string | null;
    fallback_used?: boolean;
  };
  items: CatalogProductItem[];
}

export interface CatalogCategoryItem {
  id: string;
  name: string;
  slug: string;
  product_count: number;
}

export interface ProductOfferVariant {
  variant_id: string;
  sku: string;
  variant_name: string;
  size: string | null;
  color: string | null;
  merchant_id: string;
  merchant_name: string;
  integration_type: string;
  selling_price: string;
  mrp: string;
  discount_pct: string;
  available_quantity: number;
  in_stock: boolean;
}

export interface ProductIntelligenceDetail {
  product_id: string;
  name: string;
  brand: string;
  category_name: string;
  short_description: string | null;
  description: string;
  gst_rate_pct: string;
  average_rating: string;
  review_count: number;
  normalized_comparison_fields: Record<string, string>;
  offers: ProductOfferVariant[];
}

export interface AgentProductCard {
  product_id: string;
  variant_id?: string | null;
  merchant_id?: string | null;
  merchant_name?: string | null;
  name: string;
  brand: string;
  category?: string;
  selling_price: string;
  mrp?: string | null;
  average_rating?: string;
  available_quantity?: number;
}

export interface AgentChatResponse {
  execution_id: string;
  session_id: string;
  intent: string;
  agent: string;
  mode: string;
  message: string;
  products: AgentProductCard[];
  comparison?: Record<string, unknown> | null;
  actions: Array<Record<string, unknown>>;
  execution_status: string;
}

export interface VoiceTurnResponse {
  session_id: string;
  state: string;
  selected_language: string;
  detected_language: string;
  original_transcript: string;
  normalized_query: string;
  asr_provider: string;
  asr_simulated: boolean;
  tts_provider: string;
  tts_simulated: boolean;
  text_only_fallback: boolean;
  audio_base64: string | null;
  chat_response: AgentChatResponse;
  consent_verified: boolean;
  disclaimer: string | null;
}

export interface VisualSearchResponse {
  media_record_id: string;
  provider: string;
  simulated: boolean;
  similarity_notice: string;
  extracted_attributes: Record<string, unknown>;
  total_matches: number;
  products: AgentProductCard[];
}

export interface CartValidatedItem {
  cart_item_id: string;
  product_id: string;
  product_variant_id: string;
  product_name: string;
  variant_name: string;
  sku: string;
  quantity: number;
  available_stock: number;
  cart_snapshot_price_inr: string;
  live_unit_price_inr: string;
  price_changed: boolean;
  gst_rate_pct: string;
  gst_inclusive: boolean;
  taxable_amount_inr: string;
  gst_amount_inr: string;
  line_total_inr: string;
}

export interface CartMerchantGroup {
  merchant_id: string;
  merchant_name: string;
  integration_type: string;
  estimated_delivery_days: string;
  return_window_days?: number;
  subtotal_inr: string;
  gst_amount_inr: string;
  delivery_charge_inr: string;
  discount_inr: string;
  merchant_payable_inr: string;
  items: CartValidatedItem[];
}

export interface CouponOptimizationResult {
  subtotal_inr: string;
  delivery_charge_inr: string;
  original_payable_inr: string;
  optimized_payable_inr: string;
  total_savings_inr: string;
  combinations_evaluated: number;
  selected_coupons: Array<{
    code: string;
    discount_inr: string;
    platform_funded_inr: string;
    merchant_funded_inr: string;
  }>;
  rejected_coupons: Array<{
    code: string;
    reason_code: string;
    reason_message: string;
  }>;
}

export interface CheckoutValidationResponse {
  valid: boolean;
  cart_id: string;
  cart_version: number;
  price_changes_detected: boolean;
  errors: Array<{ code: string; message: string }>;
  merchant_groups: CartMerchantGroup[];
  totals: {
    subtotal_inr: string;
    gst_amount_inr: string;
    discount_inr: string;
    delivery_charge_inr: string;
    payable_total_inr: string;
    applied_coupon_code: string | null;
  };
  coupon_optimization?: CouponOptimizationResult | null;
}

export interface CheckoutSessionResponse {
  checkout_id: string;
  checkout_number: string;
  user_id: string;
  cart_id: string;
  cart_version: number;
  status: string;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  gst_amount: string;
  delivery_charge: string;
  total_amount: string;
  coupon_code: string | null;
  expires_at: string;
  payment_reference: string | null;
  payment_status: string | null;
  order_id: string | null;
  order_number: string | null;
  merchant_groups: CartMerchantGroup[];
}

export type PaymentProviderId =
  | "local_sandbox"
  | "razorpay_test"
  | "cashfree_sandbox";

export type UpiAppChoice = "GPAY" | "PHONEPE" | "PAYTM" | "BHIM" | "ANY";

export interface PaymentProviderCapabilityRead {
  provider_id: PaymentProviderId;
  display_name: string;
  health_status: string;
  is_sandbox: boolean;
  credentials_configured: boolean;
  upi_intent: boolean;
  upi_collect: boolean;
  rupay_credit_card_on_upi: boolean;
  upi_autopay: boolean;
  mode_disclosure: string;
}

export interface PaymentProvidersListResponse {
  default_provider: PaymentProviderId;
  auto_order_payment_auth_enabled: boolean;
  upi_autopay_enabled: boolean;
  sandbox_only_enforced: boolean;
  providers: PaymentProviderCapabilityRead[];
}

export interface UpiPaymentInitiationResponse {
  payment_id: string;
  payment_reference: string;
  provider: string;
  checkout_id: string;
  upi_flow: "UPI_INTENT" | "UPI_COLLECT";
  upi_app: string | null;
  upi_vpa_masked: string | null;
  intent_uri: string | null;
  payment_link: string | null;
  status: string;
  amount_inr: string;
  currency: string;
  expires_at: string | null;
  idempotent_replay: boolean;
  is_sandbox: boolean;
  sandbox_disclosure: string;
  client_redirect_warning: string;
}

export interface UpiReturnResponse {
  payment_reference: string;
  client_reported_status: string;
  client_redirect_trusted: boolean;
  verified_provider_status: string;
  internal_payment_status: string;
  order_id: string | null;
  verification_source: string;
  message: string;
}

export interface PaymentLedgerEventRead {
  id: string;
  event_type: string;
  from_status: string | null;
  to_status: string;
  amount: string;
  currency: string;
  occurred_at: string;
}

export interface UpiRefundRead {
  id: string;
  payment_id: string;
  order_id: string;
  provider_refund_id: string | null;
  amount: string;
  currency: string;
  status: string;
  reason: string | null;
  requires_human_approval: boolean;
  approval_status: string;
}

export interface PaymentReceiptResponse {
  payment_id: string;
  payment_reference: string;
  provider: string;
  order_id: string | null;
  order_number: string | null;
  upi_flow: string | null;
  upi_app: string | null;
  upi_vpa_masked: string | null;
  intent_uri: string | null;
  status: string;
  amount_inr: string;
  currency: string;
  expires_at: string | null;
  failure_reason: string | null;
  is_sandbox: boolean;
  sandbox_disclosure: string;
  refunded_total_inr: string;
  refundable_remaining_inr: string;
  refunds: UpiRefundRead[];
  ledger_events: PaymentLedgerEventRead[];
}

export interface ProviderWebhookResponse {
  provider: string;
  event_id: string;
  event_type: string;
  processing_status: string;
  signature_verified: boolean;
  duplicate_event: boolean;
  payment_reference: string;
  payment_status: string | null;
  order_id: string | null;
  order_number: string | null;
  message: string;
}

export interface OrderSummary {
  id: string;
  order_number: string;
  user_id: string;
  status: string;
  currency: string;
  total_amount: string;
  item_count: number;
  shipment_count: number;
  created_at: string;
}

export interface OrderTrackingResponse {
  order_id: string;
  order_number: string;
  order_status: string;
  simulated: boolean;
  disclaimer: string;
  shipments: Array<{
    id: string;
    merchant_name: string | null;
    carrier_name: string | null;
    tracking_number: string | null;
    status: string;
  }>;
  timeline: Array<{
    id: string;
    event_type: string;
    description: string | null;
    occurred_at: string;
  }>;
}

export interface WatchRuleRead {
  id: string;
  user_id: string;
  product_id: string;
  product_name?: string | null;
  product_variant_id: string | null;
  merchant_id: string | null;
  rule_type: "PRICE_DROP" | "RESTOCK" | "BOTH";
  target_price: string | null;
  currency: string;
  notification_channels: string[];
  status: "ACTIVE" | "TRIGGERED" | "PAUSED" | "EXPIRED" | "CANCELLED";
  last_checked_price: string | null;
  last_in_stock: boolean | null;
  trigger_count: number;
  auto_order_enabled: boolean;
  created_at: string;
}

export interface ProductPriceHistoryResponse {
  product_id: string;
  product_name: string;
  current_lowest_price_inr: string | null;
  historical_min_price_inr: string | null;
  recommendation: string;
  advisory_only_notice: string;
}
