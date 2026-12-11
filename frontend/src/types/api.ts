export type IndicLocale =
  | "en-IN"
  | "hi-IN"
  | "ta-IN"
  | "te-IN"
  | "bn-IN"
  | "mr-IN"
  | "kn-IN";

export interface ModuleDescriptor {
  module_id: string;
  name: string;
  number: number;
  api_prefix: string;
  database_schema: string | null;
  stage: "foundation" | "active" | "unconfigured";
  responsibility: string;
  extraction_target: string;
}

export interface PostgresHealth {
  status: "healthy" | "degraded" | "unhealthy";
  latency_ms: number;
  pgvector_enabled: boolean;
  pgvector_version: string | null;
  schemas: string[];
  error?: string;
}

export interface RedisHealth {
  status: "healthy" | "degraded" | "unhealthy";
  latency_ms: number;
  key_prefix: string;
  error?: string;
}

export interface SystemHealthResponse {
  status: "ready" | "degraded" | "unhealthy";
  service: string;
  version: string;
  environment: string;
  aws_region: string;
  architecture: "modular_monolith";
  module_count: number;
  modules: ModuleDescriptor[];
  dependencies: {
    postgresql: PostgresHealth;
    redis: RedisHealth;
  };
  timestamp: string;
}

export interface DemoUserSummary {
  id: string;
  full_name: string;
  email: string;
  preferred_language: string;
  preferences?: {
    shoe_size: string | null;
    preferred_brands: string[];
    budget_max_inr: string | null;
  } | null;
}

export interface AgentProductOffer {
  product_id: string;
  variant_id: string;
  merchant_id: string;
  merchant_name: string;
  merchant_integration_type: string;
  slug: string;
  name: string;
  brand: string;
  category: string;
  sku: string;
  variant_name: string;
  size: string | null;
  color: string | null;
  currency: string;
  mrp: string;
  selling_price: string;
  discount_pct: string;
  gst_rate_pct: string;
  available_quantity: number;
  average_rating: string;
  review_count: number;
  image_url: string | null;
  attributes: Record<string, string>;
}

export interface AgentComparisonItem {
  product_id: string;
  name: string;
  brand: string;
  category: string;
  best_price_inr: string;
  mrp_inr: string;
  best_merchant_name: string;
  average_rating: string;
  review_count: number;
  specifications: Record<string, string>;
  pros: string[];
  cons: string[];
}

export interface AgentComparisonResult {
  compared_count: number;
  items: AgentComparisonItem[];
  best_value_product: string | null;
  highest_rated_product: string | null;
  summary: string;
}

export interface CartItemSummary {
  id: string;
  merchant_id: string;
  product_variant_id: string;
  quantity: number;
  unit_price_snapshot: string;
  line_total: string;
  product_name_snapshot: string;
  sku_snapshot: string;
}

export interface CartSummary {
  id: string;
  user_id: string;
  status: string;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  gst_amount: string;
  delivery_charge: string;
  total_amount: string;
  merchant_count: number;
  items: CartItemSummary[];
}

export interface AgentChatResponse {
  execution_id: string;
  session_id: string;
  intent: string;
  agent: string;
  message: string;
  products: AgentProductOffer[];
  comparison: AgentComparisonResult | null;
  cart: CartSummary | null;
  actions: Array<{
    type: string;
    label: string;
    payload: Record<string, unknown>;
  }>;
  tool_results: Array<{
    tool_name: string;
    status: string;
    duration_ms?: number;
  }>;
  mode: "live_llm" | "deterministic_demo";
  model_provider: string;
  model_name: string | null;
  execution_status: string;
  duration_ms: number;
  errors: string[];
}

export interface CatalogRelevanceSignals {
  lexical_score: number;
  lexical_rank: number | null;
  semantic_score: number;
  semantic_rank: number | null;
  typesense_rank: number | null;
  rrf_score: number;
  preference_boost: number;
  final_score: number;
  matched_fields: string[];
  explanation: string;
}

export interface CatalogSearchItem {
  product_id: string;
  variant_id: string;
  merchant_id: string;
  merchant_name: string;
  merchant_integration_type: string;
  merchant_offer_count: number;
  slug: string;
  name: string;
  brand: string;
  category: string;
  category_slug: string;
  sku: string;
  variant_name: string;
  size: string | null;
  color: string | null;
  available_sizes: string[];
  currency: string;
  mrp: string;
  selling_price: string;
  discount_pct: string;
  gst_rate_pct: string;
  available_quantity: number;
  in_stock: boolean;
  average_rating: string;
  review_count: number;
  image_url: string | null;
  attributes: Record<string, string>;
  normalized_attributes: Record<string, string>;
  relevance_signals: CatalogRelevanceSignals;
}

export interface CatalogSearchResponse {
  total: number;
  limit: number;
  offset: number;
  items: CatalogSearchItem[];
  facets: {
    categories: Array<{ slug: string; name: string; count: number }>;
    brands: Array<{ name: string; count: number }>;
    merchants: Array<{ id: string; name: string; count: number }>;
    sizes: string[];
    min_price_inr: string | null;
    max_price_inr: string | null;
  };
  search_metadata: {
    query: string | null;
    ranking_strategy: string;
    lexical_engine: string;
    semantic_mode: string;
    embedding_provider: string | null;
    embedding_model: string | null;
    embedding_cached: boolean;
    typesense_status: string;
    fallback_notice: string | null;
    applied_filters: Record<string, unknown>;
    sort_by: string;
    latency_ms: number;
  };
}

export interface CatalogCategoryItem {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  display_order: number;
  product_count: number;
}

export interface ProductIntelligenceDetail {
  product_id: string;
  slug: string;
  name: string;
  brand: string;
  category_id: string;
  category_name: string;
  category_slug: string;
  short_description: string | null;
  description: string;
  hsn_code: string | null;
  gst_rate_pct: string;
  average_rating: string;
  review_count: number;
  best_price_inr: string | null;
  mrp_inr: string | null;
  has_embedding: boolean;
  embedding_provider: string | null;
  images: Array<{
    id: string;
    image_url: string;
    alt_text: string | null;
    is_primary: boolean;
  }>;
  raw_attributes: Record<string, string>;
  normalized_comparison_fields: Record<string, string>;
  offers: Array<{
    variant_id: string;
    sku: string;
    variant_name: string;
    size: string | null;
    color: string | null;
    merchant_id: string;
    merchant_code: string;
    merchant_name: string;
    integration_type: string;
    currency: string;
    mrp: string;
    selling_price: string;
    discount_pct: string;
    stock_quantity: number;
    available_quantity: number;
    in_stock: boolean;
    warehouse_code: string | null;
  }>;
  reviews: Array<{
    id: string;
    rating: number;
    title: string | null;
    comment: string | null;
    is_verified_purchase: boolean;
    helpful_count: number;
    created_at: string;
  }>;
}

export interface CheckoutValidationIssue {
  code: string;
  severity: "ERROR" | "WARNING";
  message: string;
  sku?: string | null;
  details?: Record<string, unknown>;
}

export interface EvaluatedCouponItem {
  coupon_id: string;
  code: string;
  description: string;
  scope: string;
  merchant_id?: string | null;
  category_slug?: string | null;
  discount_type: string;
  discount_value: string;
  discount_inr: string;
  funding_source: string;
  platform_funded_inr: string;
  merchant_funded_inr: string;
  is_stackable: boolean;
  stack_group?: string | null;
  explanation: string;
}

export interface RejectedCouponItem {
  code: string;
  reason_code: string;
  reason_message: string;
  scope?: string | null;
  merchant_id?: string | null;
}

export interface MerchantDiscountAllocation {
  merchant_id: string;
  discount_inr: string;
  platform_funded_inr: string;
  merchant_funded_inr: string;
  applied_coupon_codes: string[];
}

export interface CouponOptimizationResult {
  currency: string;
  selected_coupons: EvaluatedCouponItem[];
  eligible_coupons: EvaluatedCouponItem[];
  rejected_coupons: RejectedCouponItem[];
  merchant_allocations: MerchantDiscountAllocation[];
  total_discount_inr: string;
  total_platform_funded_inr: string;
  total_merchant_funded_inr: string;
  subtotal_inr: string;
  delivery_charge_inr: string;
  original_payable_inr: string;
  optimized_payable_inr: string;
  total_savings_inr: string;
  combinations_evaluated: number;
  bounded_combination_limit: number;
  guardrail_max_discount_inr: string;
  guardrail_notes: string[];
}

export interface MerchantFulfillmentGroupRead {
  id: string;
  fulfillment_number: string;
  order_id: string;
  merchant_id: string;
  merchant_name?: string | null;
  shipment_id?: string | null;
  status: string;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  gst_amount: string;
  shipping_amount: string;
  payable_amount: string;
  platform_funded_discount: string;
  merchant_funded_discount: string;
  estimated_delivery_label?: string | null;
  return_window_days: number;
  failure_reason?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ValidatedCheckoutItem {
  cart_item_id: string;
  merchant_id: string;
  merchant_name: string;
  product_id: string;
  product_variant_id: string;
  product_name: string;
  variant_name: string;
  sku: string;
  quantity: number;
  cart_snapshot_price_inr: string;
  live_unit_price_inr: string;
  live_mrp_inr: string;
  price_changed: boolean;
  gst_rate_pct: string;
  gst_inclusive: boolean;
  taxable_amount_inr: string;
  gst_amount_inr: string;
  cgst_amount_inr?: string;
  sgst_amount_inr?: string;
  line_total_inr: string;
  available_stock: number;
  in_stock?: boolean;
  category_slug?: string | null;
  currency: string;
}

export interface MerchantCheckoutGroup {
  merchant_id: string;
  merchant_code: string;
  merchant_name: string;
  integration_type: string;
  estimated_delivery_days: string;
  is_delivery_estimate?: boolean;
  return_window_days?: number;
  free_delivery_threshold_inr: string;
  amount_to_free_delivery_inr?: string;
  subtotal_inr: string;
  taxable_amount_inr?: string;
  gst_amount_inr: string;
  cgst_amount_inr?: string;
  sgst_amount_inr?: string;
  delivery_charge_inr: string;
  discount_inr?: string;
  platform_funded_discount_inr?: string;
  merchant_funded_discount_inr?: string;
  payable_inr?: string;
  applied_coupon_codes?: string[];
  items: ValidatedCheckoutItem[];
}

export interface CheckoutValidationResponse {
  valid: boolean;
  cart_id: string;
  cart_version: number;
  user_id: string;
  shipping_address_snapshot: Record<string, string | null>;
  merchant_groups: MerchantCheckoutGroup[];
  totals: {
    currency: string;
    subtotal_inr: string;
    discount_inr: string;
    platform_funded_discount_inr?: string;
    merchant_funded_discount_inr?: string;
    taxable_amount_inr: string;
    gst_amount_inr: string;
    cgst_amount_inr?: string;
    sgst_amount_inr?: string;
    delivery_charge_inr: string;
    payable_total_inr: string;
    applied_coupon_code: string | null;
    applied_coupon_codes?: string[];
    merchant_count: number;
    item_count: number;
  };
  coupon_optimization?: CouponOptimizationResult | null;
  errors: CheckoutValidationIssue[];
  warnings: CheckoutValidationIssue[];
  price_changes_detected: boolean;
}

export interface SandboxPaymentSummary {
  sandbox_mode: true;
  disclaimer: string;
  payment_id: string;
  payment_reference: string;
  provider: string;
  payment_method: string;
  status: string;
  amount_inr: string;
  currency: string;
  upi_vpa_masked: string | null;
  order_id: string | null;
  order_number: string | null;
  checkout_session_id: string | null;
  checkout_status: string | null;
  captured_at: string | null;
  failure_reason: string | null;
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
  snapshot: {
    merchant_groups?: MerchantCheckoutGroup[];
    shipping_address?: Record<string, string | null>;
    totals?: CheckoutValidationResponse["totals"];
  };
  validation_warnings: CheckoutValidationIssue[];
  expires_at: string;
  is_expired: boolean;
  confirmed_at: string | null;
  paid_at: string | null;
  cancelled_at: string | null;
  order_id: string | null;
  order_number: string | null;
  payment_reference: string | null;
  payment_status: string | null;
  failure_reason: string | null;
  sandbox_payment: SandboxPaymentSummary | null;
  fulfillment_groups?: MerchantFulfillmentGroupRead[];
  created_at: string;
  updated_at: string;
}

export interface SandboxWebhookResponse {
  sandbox_mode: true;
  event_id: string;
  event_type: string;
  processing_status: string;
  duplicate_event: boolean;
  payment_reference: string;
  payment_status: string;
  checkout_id: string | null;
  checkout_status: string | null;
  order_id: string | null;
  order_number: string | null;
  message: string;
}

// ---------------------------------------------------------------------------
// Step 6: Post-Purchase Lifecycle & Customer Resolution Types
// ---------------------------------------------------------------------------

export interface OrderSummary {
  id: string;
  order_number: string;
  user_id: string;
  status: string;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  gst_amount: string;
  delivery_charge: string;
  total_amount: string;
  item_count: number;
  shipment_count: number;
  cancelled_at: string | null;
  delivered_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrderListResponse {
  total: number;
  orders: OrderSummary[];
}

export interface OrderItemDetail {
  id: string;
  merchant_id: string;
  product_id: string;
  product_variant_id: string;
  product_name_snapshot: string;
  sku_snapshot: string;
  quantity: number;
  unit_price: string;
  gst_rate_pct: string;
  gst_amount: string;
  discount_amount: string;
  line_total: string;
  currency: string;
  item_status: string;
}

export interface OrderDetailResponse {
  id: string;
  order_number: string;
  user_id: string;
  status: string;
  currency: string;
  subtotal_amount: string;
  discount_amount: string;
  gst_amount: string;
  delivery_charge: string;
  total_amount: string;
  notes: string | null;
  cancelled_at: string | null;
  delivered_at: string | null;
  created_at: string;
  updated_at: string;
  items: OrderItemDetail[];
}

export interface TrackingEventItem {
  id: string;
  order_id: string;
  shipment_id: string | null;
  event_type: string;
  event_source: string;
  reference_id: string | null;
  location: string | null;
  description: string | null;
  simulated: boolean;
  metadata_json: Record<string, unknown>;
  occurred_at: string;
  created_at: string;
}

export interface ShipmentTracking {
  id: string;
  order_id: string;
  merchant_id: string;
  merchant_name: string | null;
  tracking_number: string | null;
  carrier_name: string | null;
  tracking_url: string | null;
  status: string;
  shipped_at: string | null;
  estimated_delivery_at: string | null;
  delivered_at: string | null;
  simulated: boolean;
  disclaimer: string;
  events: TrackingEventItem[];
}

export interface OrderTrackingResponse {
  order_id: string;
  order_number: string;
  user_id: string;
  order_status: string;
  estimated_delivery_at: string | null;
  delivered_at: string | null;
  cancelled_at: string | null;
  simulated: boolean;
  disclaimer: string;
  shipments: ShipmentTracking[];
  timeline: TrackingEventItem[];
}

export interface CancellationEligibilityResponse {
  order_id: string;
  order_number: string;
  order_status: string;
  eligible: boolean;
  reason: string;
  cancellable_amount: string;
  currency: string;
  items: Array<{
    order_item_id: string;
    product_name: string;
    sku: string;
    quantity: number;
    item_status: string;
    eligible: boolean;
    refundable_amount: string;
    reason: string | null;
  }>;
}

export interface CancelOrderResponse {
  order_id: string;
  order_number: string;
  order_status: string;
  cancellation_scope: "FULL" | "PARTIAL";
  cancelled_item_ids: string[];
  refundable_amount: string;
  currency: string;
  inventory_released_units: number;
  payment_refunded: boolean;
  refund_note: string;
  cancellation_reference: string;
  idempotency_replayed: boolean;
}

export interface ReturnEligibilityResponse {
  order_id: string;
  order_number: string;
  order_status: string;
  eligible: boolean;
  reason: string;
  delivered_at: string | null;
  items: Array<{
    order_item_id: string;
    product_id: string;
    product_name: string;
    sku: string;
    quantity: number;
    unit_price: string;
    line_total: string;
    eligible: boolean;
    return_window_days: number;
    window_expires_at: string | null;
    reason: string;
  }>;
}

export interface ReturnRecord {
  id: string;
  return_number: string;
  order_id: string;
  order_item_id: string | null;
  user_id: string;
  merchant_id: string;
  return_type: "RETURN" | "EXCHANGE";
  quantity: number;
  reason_code: string;
  reason_details: string | null;
  status: string;
  pickup_tracking_number: string | null;
  replacement_variant_id: string | null;
  replacement_order_id: string | null;
  replacement_note: string | null;
  refund_amount: string | null;
  evidence_json: Record<string, unknown>;
  approved_by: string | null;
  rejection_reason: string | null;
  simulated: boolean;
  requested_at: string;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface RefundRecord {
  id: string;
  payment_id: string;
  order_id: string;
  refund_request_id: string | null;
  return_id: string | null;
  cancellation_reference: string | null;
  provider_refund_id: string | null;
  idempotency_key: string;
  amount: string;
  currency: string;
  status: string;
  reason: string | null;
  requires_human_approval: boolean;
  approval_status: string;
  approved_by: string | null;
  approved_at: string | null;
  escalation_reason: string | null;
  processed_at: string | null;
  simulated: boolean;
  disclaimer: string;
  created_at: string;
  updated_at: string;
}

export interface GrievanceEventRecord {
  id: string;
  grievance_id: string;
  direction: string;
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  actor_type: string;
  actor_id: string | null;
  summary: string;
  payload_json: Record<string, unknown>;
  simulated: boolean;
  created_at: string;
}

export interface GrievanceRecord {
  id: string;
  issue_number: string;
  external_igm_id: string | null;
  user_id: string;
  order_id: string;
  shipment_id: string | null;
  merchant_id: string | null;
  support_ticket_id: string | null;
  category: string;
  status: string;
  description: string;
  evidence_json: Record<string, unknown>;
  seller_reference: string | null;
  simulated: boolean;
  disclaimer: string;
  response_due_at: string;
  resolution_due_at: string;
  escalated_at: string | null;
  resolved_at: string | null;
  resolution_summary: string | null;
  events: GrievanceEventRecord[];
  created_at: string;
  updated_at: string;
}

export interface GrievanceListResponse {
  total: number;
  issues: GrievanceRecord[];
}

export interface NotificationRecord {
  id: string;
  user_id: string;
  channel: string;
  notification_type: string;
  title: string;
  body: string;
  status: string;
  reference_type: string | null;
  reference_id: string | null;
  dedup_key: string | null;
  simulated: boolean;
  metadata_json: Record<string, unknown>;
  sent_at: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationListResponse {
  total: number;
  unread_count: number;
  notifications: NotificationRecord[];
}

// ---------------------------------------------------------------------------
// Step 7: Autonomous Operations & Human Governance Dashboard Types
// ---------------------------------------------------------------------------

export type OpsRole =
  | "OPS_ADMIN"
  | "SRE_ENGINEER"
  | "CATALOG_OPS"
  | "GROWTH_OPS"
  | "FINANCE_OPS"
  | "OPS_VIEWER";

export interface OpsControlRead {
  global_kill_switch: boolean;
  kill_switch_reason: string | null;
  kill_switch_updated_by: string | null;
  disabled_integrations: string[];
  fallback_overrides: Record<string, unknown>;
  updated_at: string | null;
}

export interface OpsAgentRead {
  id: string;
  name: string;
  display_name: string;
  description: string;
  agent_type: string;
  is_active: boolean;
  is_paused: boolean;
  paused_reason: string | null;
  config_json: Record<string, unknown>;
  recent_execution_count: number;
  last_execution_status: string | null;
  last_execution_at: string | null;
}

export interface OpsExecutionRead {
  id: string;
  agent_definition_id: string;
  agent_name: string;
  status: string;
  trigger_type: string | null;
  trigger_reference: string | null;
  idempotency_key: string | null;
  user_request: string;
  duration_ms: number | null;
  retry_count: number;
  failure_class: string | null;
  dead_lettered: boolean;
  actions_proposed_json: Array<Record<string, unknown>>;
  actions_executed_json: Array<Record<string, unknown>>;
  estimated_financial_impact_inr: string | null;
  requires_human_approval: boolean;
  simulated: boolean;
  error_message: string | null;
  idempotency_replayed: boolean;
  started_at: string;
  completed_at: string | null;
  tool_calls: Array<{
    id: string;
    tool_name: string;
    status: string;
    duration_ms: number | null;
    request_payload: Record<string, unknown>;
    response_payload: Record<string, unknown>;
    error_message: string | null;
    called_at: string;
  }>;
}

export interface OpsOverviewResponse {
  control: OpsControlRead;
  agents: OpsAgentRead[];
  open_incidents: number;
  p1_p2_incidents: number;
  pending_approvals: number;
  pending_risk_findings: number;
  active_campaigns: number;
  latest_reconciliation_status: string | null;
  runtime_metrics: Record<string, unknown>;
  simulated_integrations_notice: string;
}

export interface OpsRemediationRead {
  id: string;
  incident_id: string;
  approval_id: string | null;
  action_type: string;
  risk_level: string;
  status: string;
  requires_human_approval: boolean;
  description: string;
  parameters_json: Record<string, unknown>;
  result_json: Record<string, unknown>;
  executed_by: string | null;
  executed_at: string | null;
  simulated: boolean;
  created_at: string;
}

export interface OpsIncidentRead {
  id: string;
  incident_number: string;
  severity: "P1" | "P2" | "P3" | "P4";
  status: string;
  title: string;
  detection_source: string;
  affected_component: string;
  probable_root_cause: string;
  recommended_actions_json: Array<Record<string, unknown>>;
  metrics_snapshot_json: Record<string, unknown>;
  timeline_json: Array<Record<string, unknown>>;
  simulated: boolean;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  resolution_summary: string | null;
  remediations: OpsRemediationRead[];
  created_at: string;
  updated_at: string;
}

export interface MerchantOnboardingJobRead {
  id: string;
  merchant_id: string;
  approval_id: string | null;
  status: string;
  business_category: string | null;
  integration_type: string;
  validation_checks_json: Record<string, unknown>;
  issues_json: Array<Record<string, unknown>>;
  reviewed_by: string | null;
  reviewed_at: string | null;
  activated_at: string | null;
  created_at: string;
}

export interface CatalogQualityReportRead {
  id: string;
  merchant_id: string;
  import_job_id: string | null;
  source_type: string;
  total_records: number;
  accepted_products: number;
  rejected_products: number;
  duplicate_products: number;
  review_required_products: number;
  price_anomalies: number;
  missing_attributes: number;
  prohibited_flagged: number;
  counterfeit_flagged: number;
  quality_score: string;
  processing_duration_ms: number;
  findings_json: Array<Record<string, unknown>>;
  normalization_log_json: Array<Record<string, unknown>>;
  created_at: string;
}

export interface GrowthInsightsResponse {
  generated_at: string;
  total_carts: number;
  abandoned_carts: number;
  abandonment_rate_pct: string;
  total_orders: number;
  checkout_conversion_pct: string;
  repeat_customers: number;
  average_order_value_inr: string;
  coupon_redemptions: number;
  refund_rate_pct: string;
  cancellation_rate_pct: string;
  merchant_performance: Array<{
    merchant_id: string;
    merchant_name: string;
    items_sold: number;
    gmv_inr: string;
  }>;
  top_products: Array<{
    product_name: string;
    units_sold: number;
    revenue_inr: string;
  }>;
  retention_cohorts: Array<{ cohort: string; count: number }>;
  recommended_opportunities: string[];
  guardrail_limits: Record<string, string>;
}

export interface GrowthCampaignRead {
  id: string;
  campaign_code: string;
  name: string;
  campaign_type: string;
  target_cohort: string;
  merchant_id: string | null;
  approval_id: string | null;
  status: string;
  currency: string;
  budget_cap_inr: string;
  spent_inr: string;
  discount_pct: string;
  max_discount_per_order_inr: string;
  max_discount_per_customer_inr: string;
  estimated_margin_pct: string;
  min_margin_pct: string;
  guardrail_passed: boolean;
  guardrail_notes: string | null;
  message_template: string;
  approved_by: string | null;
  activated_at: string | null;
  simulated: boolean;
  events: Array<{
    id: string;
    event_type: string;
    consent_verified: boolean;
    simulated: boolean;
    created_at: string;
  }>;
  created_at: string;
}

export interface ReconciliationBatchRead {
  id: string;
  batch_number: string;
  period_start: string;
  period_end: string;
  status: string;
  total_orders: number;
  total_captured_payments: number;
  total_refunds: number;
  total_settlement_records: number;
  matched_records: number;
  unmatched_records: number;
  total_discrepancy_inr: string;
  summary_json: Record<string, unknown>;
  items: Array<{
    id: string;
    record_type: string;
    reference_id: string;
    status: string;
    expected_amount_inr: string;
    actual_amount_inr: string;
    discrepancy_inr: string;
    details_json: Record<string, unknown>;
  }>;
  created_at: string;
}

export interface FraudRiskFindingRead {
  id: string;
  finding_number: string;
  rule_id: string;
  entity_type: string;
  entity_id: string;
  label: string;
  severity: string;
  evidence_json: Record<string, unknown>;
  recommended_action: string;
  review_status: string;
  detected_at: string;
  reviewed_by: string | null;
  review_notes: string | null;
  reviewed_at: string | null;
}

export interface OpsApprovalRead {
  id: string;
  approval_number: string;
  agent_name: string;
  action_type: string;
  resource_type: string;
  resource_id: string;
  title: string;
  summary: string;
  risk_level: string;
  estimated_financial_impact_inr: string | null;
  status: string;
  requested_by: string;
  decided_by: string | null;
  decision_notes: string | null;
  decided_at: string | null;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Step 8: Indic Voice & Multimodal Discovery Types
// ---------------------------------------------------------------------------

export type IndicLanguageCode =
  | "en"
  | "hi"
  | "hinglish"
  | "mr"
  | "ta"
  | "te"
  | "bn"
  | "gu"
  | "kn";

export type VoiceLifecycleState =
  | "IDLE"
  | "LISTENING"
  | "TRANSCRIBING"
  | "PROCESSING"
  | "SPEAKING"
  | "PERMISSION_DENIED"
  | "TRANSCRIPTION_FAILED"
  | "PROCESSING_FAILED"
  | "SPEECH_GENERATION_FAILED"
  | "CANCELLED";

export interface VoiceLanguageInfo {
  code: IndicLanguageCode;
  locale: string;
  name: string;
  native_name: string;
  script: string;
  asr_supported: boolean;
  tts_supported: boolean;
}

export interface VoiceProvidersResponse {
  configured_asr_provider: string;
  active_asr_provider: string;
  asr_simulated: boolean;
  configured_tts_provider: string;
  active_tts_provider: string;
  tts_simulated: boolean;
  configured_vision_provider: string;
  active_vision_provider: string;
  vision_simulated: boolean;
  max_audio_bytes: number;
  max_audio_duration_seconds: number;
  max_image_bytes: number;
  media_retention_seconds: number;
}

export interface VoiceTurnResponse {
  session_id: string;
  state: VoiceLifecycleState;
  selected_language: string;
  detected_language: string;
  original_transcript: string;
  normalized_query: string;
  is_code_mixed: boolean;
  asr_provider: string;
  asr_simulated: boolean;
  tts_provider: string;
  tts_simulated: boolean;
  text_only_fallback: boolean;
  audio_base64: string | null;
  audio_mime_type: string | null;
  chat_response: AgentChatResponse;
  timings_ms: Record<string, number>;
  consent_verified: boolean;
  disclaimer: string | null;
}

export interface VisualAttributes {
  category: string;
  brand: string | null;
  color: string | null;
  pattern: string | null;
  material: string | null;
  silhouette: string | null;
  style: string | null;
  visible_identifiers: string[];
  specifications: Record<string, string>;
  search_query: string;
  confidence: number;
}

export interface VisualSearchProductMatch {
  product_id: string;
  variant_id: string;
  merchant_id: string;
  merchant_name: string;
  name: string;
  brand: string;
  category: string;
  sku: string;
  variant_name: string;
  selling_price: string;
  mrp: string;
  currency: string;
  in_stock: boolean;
  available_quantity: number;
  average_rating: string;
  image_url: string | null;
  match_confidence: number;
  match_explanation: string;
  add_to_cart_payload: {
    user_id: string;
    merchant_id: string;
    product_variant_id: string;
    quantity: number;
  };
}

export interface VisualSearchResponse {
  media_record_id: string;
  exif_stripped: boolean;
  width_px: number;
  height_px: number;
  provider: string;
  simulated: boolean;
  similarity_notice: string;
  extracted_attributes: VisualAttributes;
  total_matches: number;
  products: VisualSearchProductMatch[];
  timings_ms: Record<string, number>;
  retention_status: string;
  retention_expires_at: string;
}

// ---------------------------------------------------------------------------
// Step 10: Autonomous Price-Drop & Restock Watchdogs Types
// ---------------------------------------------------------------------------

export type WatchRuleType = "PRICE_DROP" | "RESTOCK" | "BOTH";
export type WatchRuleStatus =
  | "ACTIVE"
  | "PAUSED"
  | "TRIGGERED"
  | "EXPIRED"
  | "CANCELLED";

export interface WatchRuleRead {
  id: string;
  user_id: string;
  product_id: string;
  product_name: string | null;
  product_brand: string | null;
  product_variant_id: string | null;
  variant_name: string | null;
  sku: string | null;
  merchant_id: string | null;
  merchant_name: string | null;
  rule_type: WatchRuleType;
  target_price: string | null;
  currency: string;
  notification_channels: string[];
  status: WatchRuleStatus;
  expires_at: string | null;
  last_checked_price: string | null;
  last_checked_at: string | null;
  last_in_stock: boolean | null;
  last_triggered_price: string | null;
  last_triggered_stock: boolean | null;
  trigger_count: number;
  retry_count: number;
  last_error: string | null;
  auto_order_enabled: boolean;
  auto_order_max_inr: string | null;
  auto_order_consent_confirmed: boolean;
  auto_order_available: boolean;
  auto_order_disclosure: string;
  triggered_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WatchRuleEventRead {
  id: string;
  alert_id: string;
  user_id: string;
  event_type: string;
  merchant_id: string | null;
  previous_price: string | null;
  current_price: string | null;
  previous_in_stock: boolean | null;
  current_in_stock: boolean | null;
  trigger_reason: string | null;
  worker_id: string | null;
  metadata_json: Record<string, unknown>;
  occurred_at: string;
}

export interface PriceHistoryPointRead {
  id: string;
  product_id: string;
  product_variant_id: string;
  merchant_id: string;
  merchant_name: string | null;
  selling_price: string;
  mrp: string;
  currency: string;
  available_quantity: number;
  in_stock: boolean;
  source: string;
  recorded_at: string;
}

export interface ProductPriceHistoryResponse {
  product_id: string;
  product_name: string;
  current_lowest_price_inr: string | null;
  historical_min_price_inr: string | null;
  historical_max_price_inr: string | null;
  historical_avg_price_inr: string | null;
  current_in_stock: boolean;
  points: PriceHistoryPointRead[];
  recommendation: string;
  advisory_only_notice: string;
}

export interface WatchdogPollRunRead {
  id: string;
  worker_id: string;
  trigger_source: string;
  status: string;
  rules_claimed: number;
  rules_processed: number;
  alerts_triggered: number;
  errors_count: number;
  recovered_stale_locks: number;
  started_at: string;
  completed_at: string | null;
  error_summary: string | null;
}

export interface WatchdogStatusResponse {
  worker_running: boolean;
  scheduler_mode: string;
  poll_interval_seconds: number;
  lease_seconds: number;
  auto_order_payment_auth_enabled: boolean;
  monitoring_disclosure: string;
  rule_counts_by_status: Record<string, number>;
  recent_poll_runs: WatchdogPollRunRead[];
}

// ---------------------------------------------------------------------------
// Step 11: ONDC Beckn v1.2.0 Buyer App Connector Types
// ---------------------------------------------------------------------------

export interface OndcNormalizedOffer {
  bpp_id: string;
  bpp_uri: string;
  provider_id: string;
  provider_name: string;
  merchant_id: string | null;
  merchant_code: string | null;
  product_id: string | null;
  product_variant_id: string | null;
  item_id: string;
  title: string;
  brand: string | null;
  category: string | null;
  sku: string | null;
  price_inr: string;
  mrp_inr: string | null;
  currency: string;
  gst_rate_pct: string;
  shipping_charge_inr: string;
  in_stock: boolean;
  available_quantity: number;
  fulfillment_id: string;
  fulfillment_type: string;
  estimated_delivery_label: string;
  return_window_days: number;
  returnable: boolean;
  cancellable: boolean;
  is_inventory_reserved: boolean;
  network_label: string;
  simulated: boolean;
}

export interface OndcSearchResponse {
  transaction_id: string;
  correlation_id: string;
  message_id: string;
  lifecycle_state: string;
  environment: string;
  protocol_version: string;
  domain: string;
  simulated: boolean;
  simulation_disclosure: string;
  sellers_queried: number;
  sellers_responded: number;
  sellers_failed: Array<Record<string, unknown>>;
  offers: OndcNormalizedOffer[];
  disclaimer: string;
}

export interface OndcSellerQuoteRead {
  bpp_id: string;
  bpp_uri: string;
  provider_id: string;
  provider_name: string;
  merchant_id: string | null;
  quote_ref: string;
  subtotal_inr: string;
  gst_amount_inr: string;
  shipping_charge_inr: string;
  total_inr: string;
  currency: string;
  price_changed: boolean;
  price_change_detail: string | null;
  stock_available: boolean;
  estimated_delivery_label: string;
  status: string;
  error_message: string | null;
  items: Array<Record<string, unknown>>;
}

export interface OndcSelectResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  seller_quotes: OndcSellerQuoteRead[];
  grand_total_inr: string;
  currency: string;
  revalidation_warnings: string[];
  has_blocking_issues: boolean;
  partial_seller_failures: Array<Record<string, unknown>>;
}

export interface OndcInitResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  checkout_session_id: string | null;
  requires_explicit_user_confirmation: boolean;
  grand_total_inr: string;
  subtotal_inr: string;
  gst_amount_inr: string;
  shipping_amount_inr: string;
  currency: string;
  seller_terms: Array<Record<string, unknown>>;
  partial_seller_failures: Array<Record<string, unknown>>;
  revalidation_warnings: string[];
}

export interface OndcFulfillmentGroupRead {
  fulfillment_group_id: string;
  fulfillment_number: string;
  merchant_id: string;
  bpp_id: string | null;
  provider_id: string | null;
  seller_order_ref: string | null;
  status: string;
  payable_amount_inr: string;
  estimated_delivery_label: string | null;
  simulated: boolean;
}

export interface OndcConfirmResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  idempotent_replay: boolean;
  order_id: string | null;
  order_number: string | null;
  order_status: string | null;
  payment_id: string | null;
  payment_status: string | null;
  payable_amount_inr: string;
  currency: string;
  fulfillment_groups: OndcFulfillmentGroupRead[];
  partial_seller_failures: Array<Record<string, unknown>>;
  deferred_callbacks: Array<Record<string, unknown>>;
}

export interface OndcStatusResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  order_id: string | null;
  order_number: string | null;
  parent_order_status: string | null;
  seller_fulfillments: OndcFulfillmentGroupRead[];
}

export interface OndcCancelResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  order_id: string | null;
  parent_order_status: string | null;
  cancelled_bpp_ids: string[];
  seller_fulfillments: OndcFulfillmentGroupRead[];
}

export interface OndcUpdateResponse {
  transaction_id: string;
  message_id: string;
  lifecycle_state: string;
  simulated: boolean;
  bpp_id: string;
  update_target: string;
  ack_status: string;
  seller_response: Record<string, unknown>;
}

export interface OndcProtocolMessageRead {
  id: string;
  transaction_id: string;
  message_id: string;
  direction: string;
  action: string;
  bpp_id: string | null;
  ack_status: string;
  signature_verified: boolean;
  http_status: number | null;
  retry_count: number;
  idempotency_key: string;
  payload_metadata_json: Record<string, unknown>;
  error_code: string | null;
  error_message: string | null;
  occurred_at: string;
}

export interface OndcDeadLetterRead {
  id: string;
  transaction_id: string;
  message_id: string | null;
  action: string;
  bpp_id: string | null;
  reason_code: string;
  error_detail: string;
  retry_attempts: number;
  resolved: boolean;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface OndcTransactionSummaryRead {
  id: string;
  transaction_id: string;
  user_id: string;
  correlation_id: string;
  environment: string;
  domain: string;
  protocol_version: string;
  city: string;
  lifecycle_state: string;
  selected_bpp_id: string | null;
  checkout_session_id: string | null;
  order_id: string | null;
  quoted_total_inr: string | null;
  currency: string;
  simulated: boolean;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface OndcTransactionDetailResponse {
  transaction: OndcTransactionSummaryRead;
  offers: OndcNormalizedOffer[];
  selected_quote: Record<string, unknown>;
  seller_orders: Record<string, unknown>;
  messages: OndcProtocolMessageRead[];
  dead_letters: OndcDeadLetterRead[];
  simulation_disclosure: string;
}

export interface OndcNetworkHealthResponse {
  environment: string;
  protocol_version: string;
  domain: string;
  bap_id: string;
  bap_uri: string;
  signing_algorithm: string;
  digest_algorithm: string;
  bap_key_configured: boolean;
  sandbox_credentials_configured: boolean;
  live_network_connected: boolean;
  connectivity_status: "SIMULATOR_ONLY" | "SANDBOX_REACHABLE" | "SANDBOX_UNREACHABLE";
  connectivity_detail: string;
  simulated_sellers: Array<{
    bpp_id: string;
    provider_id: string;
    display_name: string;
    merchant_code: string;
    unique_key_id: string;
    simulated: boolean;
  }>;
  transaction_count: number;
  dead_letter_count: number;
}

// ---------------------------------------------------------------------------
// Step 12: Native UPI Payment & Settlement Engine Types
// ---------------------------------------------------------------------------

export type PaymentProviderId =
  | "local_sandbox"
  | "razorpay_test"
  | "cashfree_sandbox";

export type UpiAppChoice =
  | "GPAY"
  | "PHONEPE"
  | "PAYTM"
  | "BHIM"
  | "CRED"
  | "ANY";

export interface PaymentProviderCapabilityRead {
  provider_id: PaymentProviderId;
  display_name: string;
  db_provider_code: string;
  is_sandbox: boolean;
  credentials_configured: boolean;
  health_status: "HEALTHY" | "UNCONFIGURED" | "DEGRADED" | "UNAVAILABLE";
  health_detail: string;
  upi_intent: boolean;
  upi_collect: boolean;
  rupay_credit_card_on_upi: boolean;
  rupay_cc_disclosure: string;
  upi_autopay: boolean;
  autopay_disclosure: string;
  refunds: boolean;
  settlement_reports: boolean;
  supported_upi_apps: string[];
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
  provider_order_id: string | null;
  provider_payment_id: string | null;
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
  payment_id: string;
  checkout_session_id: string | null;
  order_id: string | null;
  provider: string;
  event_type: string;
  from_status: string | null;
  to_status: string;
  amount: string;
  currency: string;
  actor_type: string;
  actor_id: string | null;
  idempotency_key: string;
  metadata_json: Record<string, unknown>;
  occurred_at: string;
}

export interface UpiRefundRead {
  id: string;
  payment_id: string;
  order_id: string;
  provider_refund_id: string | null;
  idempotency_key: string;
  amount: string;
  currency: string;
  status: string;
  reason: string | null;
  requires_human_approval: boolean;
  approval_status: string;
  processed_at: string | null;
  created_at: string;
}

export interface PaymentReceiptResponse {
  payment_id: string;
  payment_reference: string;
  provider: string;
  provider_order_id: string | null;
  provider_payment_id: string | null;
  checkout_session_id: string | null;
  order_id: string | null;
  order_number: string | null;
  payment_method: string;
  upi_flow: string | null;
  upi_app: string | null;
  upi_vpa_masked: string | null;
  intent_uri: string | null;
  status: string;
  amount_inr: string;
  currency: string;
  captured_at: string | null;
  expires_at: string | null;
  failure_code: string | null;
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
  processing_status: "PROCESSED" | "IGNORED" | "FAILED";
  signature_verified: boolean;
  duplicate_event: boolean;
  out_of_order_or_contradictory: boolean;
  payment_reference: string;
  payment_status: string | null;
  order_id: string | null;
  order_number: string | null;
  refund_id: string | null;
  refund_status: string | null;
  message: string;
}

export interface SettlementExceptionRead {
  id: string;
  batch_id: string;
  payment_id: string | null;
  order_id: string | null;
  provider_payment_id: string | null;
  provider_refund_id: string | null;
  settlement_reference: string | null;
  utr_number: string | null;
  exception_type: string;
  expected_amount: string;
  reported_amount: string;
  discrepancy_amount: string;
  currency: string;
  status: string;
  details_json: Record<string, unknown>;
  created_at: string;
}

export interface SettlementBatchRead {
  id: string;
  provider: string;
  report_reference: string;
  report_date: string;
  status: string;
  total_rows: number;
  matched_count: number;
  exception_count: number;
  unmatched_count: number;
  short_paid_count: number;
  overpaid_count: number;
  duplicate_count: number;
  total_gross_inr: string;
  total_net_inr: string;
  currency: string;
  simulated: boolean;
  summary_json: Record<string, unknown>;
  exceptions: SettlementExceptionRead[];
  created_at: string;
}

export interface AutoPayCapabilitiesResponse {
  upi_autopay_enabled: boolean;
  auto_order_payment_auth_enabled: boolean;
  provider_mandate_support_verified: boolean;
  max_per_order_cap_inr: string;
  monthly_cap_inr: string;
  allowed_operations: string[];
  disabled_reason: string;
  llm_guardrail_notice: string;
}
