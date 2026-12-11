import { describe, expect, it, vi } from "vitest";

import { GET as getHealth } from "@/app/api/health/route";
import { searchCatalogProducts } from "@/features/catalog/api";
import {
  applyCartCoupons,
  confirmCheckoutSession,
  fetchCheckoutSession,
  fetchOrderFulfillmentGroups,
  optimizeCartCoupons,
  refreshCartPrices,
  removeCartItem,
  updateCartItemQuantity,
  validateCheckoutCart,
} from "@/features/checkout/api";
import { ApiError, setRuntimeAuthSession } from "@/lib/api-client";
import { ensureDemoLogin, logoutDemoSession } from "@/lib/auth";
import { sendAgentChatMessage } from "@/features/commerce/api";
import {
  executeOndcCancel,
  executeOndcConfirm,
  executeOndcInit,
  executeOndcSearch,
  executeOndcSelect,
  executeOndcStatus,
  fetchOndcHealth,
} from "@/features/ondc/api";
import {
  fetchAutoPayCapabilities,
  fetchPaymentProviders,
  fetchUpiPaymentReceipt,
  importSettlementReport,
  initiateUpiCollect,
  initiateUpiIntent,
  initiateUpiRefund,
  triggerUpiSandboxWebhook,
  verifyUpiReturn,
} from "@/features/payments/api";
import {
  acknowledgeOpsIncident,
  approveGrowthCampaign,
  decideOpsApproval,
  fetchCatalogReports,
  fetchOpsOverview,
  onboardMerchant,
  pauseOpsAgent,
  resolveOpsIncident,
  reviewRiskFinding,
  runFinanceReconciliation,
  setGlobalKillSwitch,
} from "@/features/ops/api";
import {
  approveRefundRequest,
  cancelOrderRequest,
  createGrievanceIssue,
  createReturnOrExchange,
  fetchOrderTracking,
  fetchOrders,
  initiateRefundRequest,
} from "@/features/orders/api";
import {
  fetchVoiceLanguages,
  fetchVoiceProviders,
  interruptVoiceSession,
  runVisualProductSearch,
  setVoiceConsent,
  submitVoiceTurn,
} from "@/features/voice/api";
import {
  createWatchRule,
  deleteWatchRule,
  fetchProductPriceHistory,
  fetchWatchdogStatus,
  fetchWatchRules,
  pauseWatchRule,
  resumeWatchRule,
  setWatchdogWhatsappConsent,
  triggerWatchdogPoll,
} from "@/features/watchlist/api";
import { cn } from "@/lib/utils";
import { useSessionStore } from "@/stores/session-store";

describe("Frontend foundation checks", () => {
  it("returns 200 healthy JSON from /api/health", async () => {
    const response = await getHealth();
    expect(response.status).toBe(200);
    const body = (await response.json()) as {
      status: string;
      service: string;
    };
    expect(body.status).toBe("healthy");
    expect(body.service).toBe("agentic-commerce-frontend");
  });

  it("updates Zustand session store locale and sessionId", () => {
    useSessionStore.getState().setLocale("hi-IN");
    useSessionStore.getState().setSessionId("sess_demo_123");
    const state = useSessionStore.getState();
    expect(state.locale).toBe("hi-IN");
    expect(state.sessionId).toBe("sess_demo_123");
  });

  it("merges Tailwind classes cleanly via cn()", () => {
    expect(cn("px-2 py-1", "px-4")).toBe("py-1 px-4");
  });

  it("posts structured chat payload to /api/v1/agents/chat", async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({
        execution_id: "exec-1",
        session_id: "sess-1",
        intent: "PRODUCT_SEARCH",
        agent: "product_discovery",
        message: "Found 1 matching product",
        products: [],
        comparison: null,
        cart: null,
        actions: [],
        tool_results: [],
        mode: "deterministic_demo",
        model_provider: "deterministic_demo",
        model_name: null,
        execution_status: "COMPLETED",
        duration_ms: 42,
        errors: [],
      }),
    });
    vi.stubGlobal("fetch", mockFetch);

    try {
      const result = await sendAgentChatMessage({
        user_id: "u-1",
        session_id: "sess-1",
        message: "I need running shoes under 2500",
        language: "en",
      });
      expect(result.intent).toBe("PRODUCT_SEARCH");
      expect(result.agent).toBe("product_discovery");
      expect(mockFetch).toHaveBeenCalledTimes(1);
      const [calledUrl] = mockFetch.mock.calls[0] as [string];
      expect(calledUrl).toContain("/api/v1/agents/chat");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("serializes hybrid search filters and sort_by to /api/v1/catalog/search", async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({
        total: 1,
        limit: 24,
        offset: 0,
        items: [],
        facets: {
          categories: [],
          brands: [],
          merchants: [],
          sizes: [],
          min_price_inr: null,
          max_price_inr: null,
        },
        search_metadata: {
          query: "running shoes",
          ranking_strategy: "weighted_rrf_pg_fts_pgvector",
          lexical_engine: "postgresql_fts_gin",
          semantic_mode: "deterministic_fallback_pgvector",
          embedding_provider: "deterministic_local_hash",
          embedding_model: "deterministic-hash-1536d-v1",
          embedding_cached: false,
          typesense_status: "not_configured",
          fallback_notice: "deterministic fallback",
          applied_filters: {},
          sort_by: "price_asc",
          latency_ms: 15,
        },
      }),
    });
    vi.stubGlobal("fetch", mockFetch);

    try {
      const res = await searchCatalogProducts({
        q: "running shoes",
        category: "footwear",
        max_price: "2500",
        size: "UK 9",
        in_stock: true,
        sort_by: "price_asc",
      });
      expect(res.search_metadata.ranking_strategy).toBe(
        "weighted_rrf_pg_fts_pgvector"
      );
      const [calledUrl] = mockFetch.mock.calls[0] as [string];
      expect(calledUrl).toContain("/api/v1/catalog/search?");
      expect(calledUrl).toContain("q=running+shoes");
      expect(calledUrl).toContain("category=footwear");
      expect(calledUrl).toContain("max_price=2500");
      expect(calledUrl).toContain("in_stock=true");
      expect(calledUrl).toContain("sort_by=price_asc");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("sends explicit user confirmation payload to /api/v1/checkout/sessions/{id}/confirm", async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({
        checkout_id: "chk-1",
        checkout_number: "CHK-001",
        status: "PAID",
        order_id: "ord-1",
        order_number: "ORD-001",
      }),
    });
    vi.stubGlobal("fetch", mockFetch);

    try {
      const res = await confirmCheckoutSession("chk-1", {
        user_id: "u-1",
        explicit_user_confirmation: true,
        confirmation_actor: "USER",
        idempotency_key: "conf_test_01",
        payment_method: "UPI",
        simulated_outcome: "SUCCESS",
      });
      expect(res.status).toBe("PAID");
      const [calledUrl, init] = mockFetch.mock.calls[0] as [string, RequestInit];
      expect(calledUrl).toContain("/api/v1/checkout/sessions/chk-1/confirm");
      expect(String(init.body)).toContain('"explicit_user_confirmation":true');
      expect(String(init.body)).toContain('"confirmation_actor":"USER"');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("loads order history and multi-merchant simulated tracking timeline", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          total: 1,
          orders: [
            {
              id: "ord-1",
              order_number: "ORD-2026-001",
              user_id: "u-1",
              status: "DELIVERED",
              currency: "INR",
              subtotal_amount: "2000.00",
              discount_amount: "0.00",
              gst_amount: "360.00",
              delivery_charge: "0.00",
              total_amount: "2360.00",
              item_count: 1,
              shipment_count: 2,
              cancelled_at: null,
              delivered_at: "2026-12-08T10:00:00Z",
              created_at: "2026-12-08T08:00:00Z",
              updated_at: "2026-12-08T10:00:00Z",
            },
          ],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          order_id: "ord-1",
          order_number: "ORD-2026-001",
          user_id: "u-1",
          order_status: "DELIVERED",
          estimated_delivery_at: null,
          delivered_at: "2026-12-08T10:00:00Z",
          cancelled_at: null,
          simulated: true,
          disclaimer: "Simulated local tracking",
          shipments: [],
          timeline: [{ id: "ev-1", event_type: "DELIVERED", simulated: true }],
        }),
      });
    vi.stubGlobal("fetch", mockFetch);

    try {
      const list = await fetchOrders("u-1");
      expect(list.total).toBe(1);
      expect(list.orders[0]?.order_number).toBe("ORD-2026-001");
      const trk = await fetchOrderTracking("ord-1", "u-1");
      expect(trk.simulated).toBe(true);
      expect(trk.order_status).toBe("DELIVERED");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("handles cancellation, return/exchange, human-approved refunds, grievances, and errors", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          order_id: "ord-1",
          order_number: "ORD-2026-001",
          order_status: "CANCELLED",
          cancellation_scope: "FULL",
          cancelled_item_ids: ["item-1"],
          refundable_amount: "2360.00",
          currency: "INR",
          inventory_released_units: 1,
          payment_refunded: false,
          refund_note: "Refund must be initiated separately",
          cancellation_reference: "CANC-001",
          idempotency_replayed: false,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          id: "ret-1",
          return_number: "RET-001",
          return_type: "EXCHANGE",
          status: "REQUESTED",
          replacement_order_id: null,
          simulated: true,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          id: "rf-1",
          amount: "6500.00",
          status: "REQUESTED",
          requires_human_approval: true,
          approval_status: "PENDING_HUMAN_APPROVAL",
          simulated: true,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          id: "rf-1",
          amount: "6500.00",
          status: "SUCCEEDED",
          approval_status: "APPROVED",
          simulated: true,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          id: "igm-1",
          issue_number: "IGM-2026-001",
          status: "OPEN",
          simulated: true,
        }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 409,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          error_code: "INVALID_STATE_TRANSITION",
          message: "Cannot cancel after delivery",
        }),
      });
    vi.stubGlobal("fetch", mockFetch);

    try {
      const canc = await cancelOrderRequest("ord-1", {
        user_id: "u-1",
        reason: "Ordered wrong color",
      });
      expect(canc.payment_refunded).toBe(false);

      const ret = await createReturnOrExchange("ord-1", {
        user_id: "u-1",
        return_type: "EXCHANGE",
        reason_code: "SIZE_ISSUE",
        replacement_variant_id: "var-2",
      });
      expect(ret.replacement_order_id).toBeNull();

      const rf = await initiateRefundRequest("ord-1", {
        user_id: "u-1",
        amount: "6500.00",
        reason: "High value return",
      });
      expect(rf.requires_human_approval).toBe(true);

      const approved = await approveRefundRequest("rf-1", {
        approver_id: "ops-lead",
        approved: true,
      });
      expect(approved.status).toBe("SUCCEEDED");

      const igm = await createGrievanceIssue({
        user_id: "u-1",
        order_id: "ord-1",
        category: "DAMAGED_PRODUCT",
        description: "Box crushed",
      });
      expect(igm.simulated).toBe(true);

      await expect(
        cancelOrderRequest("ord-1", { user_id: "u-1", reason: "Late cancel" })
      ).rejects.toBeInstanceOf(ApiError);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("covers ops dashboard overview, SRE incidents, onboarding, catalog, growth, finance, kill switches & approvals", async () => {
    const auth = { role: "OPS_ADMIN" as const, actor: "vitest-admin" };
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonOk({
          control: { global_kill_switch: false, disabled_integrations: [], fallback_overrides: {} },
          agents: [{ id: "ag-1", name: "sre_devops_agent", is_paused: false }],
          open_incidents: 1,
          p1_p2_incidents: 1,
          pending_approvals: 2,
          pending_risk_findings: 1,
          active_campaigns: 1,
          latest_reconciliation_status: "COMPLETED",
          runtime_metrics: {},
          simulated_integrations_notice: "Local simulators active",
        })
      )
      .mockResolvedValueOnce(jsonOk({ id: "inc-1", status: "ACKNOWLEDGED" }))
      .mockResolvedValueOnce(jsonOk({ id: "inc-1", status: "RESOLVED" }))
      .mockResolvedValueOnce(jsonOk({ id: "job-1", status: "NEEDS_REVIEW" }, 201))
      .mockResolvedValueOnce(jsonOk({ total: 1, reports: [{ id: "rep-1", quality_score: "85.00" }] }))
      .mockResolvedValueOnce(jsonOk({ id: "cmp-1", status: "APPROVED" }))
      .mockResolvedValueOnce(jsonOk({ id: "bat-1", status: "DISCREPANCY_FOUND" }, 201))
      .mockResolvedValueOnce(jsonOk({ id: "rsk-1", review_status: "CLEARED" }))
      .mockResolvedValueOnce(jsonOk({ id: "ag-1", is_paused: true }))
      .mockResolvedValueOnce(jsonOk({ global_kill_switch: true }))
      .mockResolvedValueOnce(jsonOk({ id: "apr-1", status: "APPROVED" }));
    vi.stubGlobal("fetch", mockFetch);

    try {
      const ov = await fetchOpsOverview(auth);
      expect(ov.agents[0]?.name).toBe("sre_devops_agent");

      const ack = await acknowledgeOpsIncident(auth, "inc-1", "Looking");
      expect(ack.status).toBe("ACKNOWLEDGED");

      const res = await resolveOpsIncident(auth, "inc-1", "Fixed");
      expect(res.status).toBe("RESOLVED");

      const ob = await onboardMerchant(auth, "m-1", { feed_format: "CSV" });
      expect(ob.status).toBe("NEEDS_REVIEW");

      const reps = await fetchCatalogReports(auth);
      expect(reps.total).toBe(1);

      const cmp = await approveGrowthCampaign(auth, "cmp-1", "OK");
      expect(cmp.status).toBe("APPROVED");

      const rec = await runFinanceReconciliation(auth, 30);
      expect(rec.status).toBe("DISCREPANCY_FOUND");

      const rev = await reviewRiskFinding(auth, "rsk-1", {
        review_status: "CLEARED",
        review_notes: "Legitimate",
      });
      expect(rev.review_status).toBe("CLEARED");

      const paused = await pauseOpsAgent(auth, "ag-1", "Maintenance");
      expect(paused.is_paused).toBe(true);

      const ks = await setGlobalKillSwitch(auth, {
        enabled: true,
        reason: "Emergency stop",
      });
      expect(ks.global_kill_switch).toBe(true);

      const apr = await decideOpsApproval(auth, "apr-1", "approve", "Approved");
      expect(apr.status).toBe("APPROVED");

      // Verify auth headers sent on ops requests
      const [, firstInit] = mockFetch.mock.calls[0] as [string, RequestInit];
      const hdrs = firstInit.headers as Record<string, string>;
      expect(hdrs["X-Ops-API-Key"]).toBe("demo-ops-admin-key");
      expect(hdrs["X-Ops-Role"]).toBe("OPS_ADMIN");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("covers Indic voice consent, 9 languages, recording turn, barge-in interrupt, text fallback & visual search", async () => {
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      // 1. Providers & 9 languages
      .mockResolvedValueOnce(
        jsonOk({
          configured_asr_provider: "local_demo",
          active_asr_provider: "local_demo",
          asr_simulated: true,
          configured_tts_provider: "local_demo",
          active_tts_provider: "local_demo",
          tts_simulated: true,
          configured_vision_provider: "local_demo",
          active_vision_provider: "local_demo",
          vision_simulated: true,
        })
      )
      .mockResolvedValueOnce(
        jsonOk([
          { code: "en", locale: "en-IN", name: "English", native_name: "English", script: "Latin" },
          { code: "hi", locale: "hi-IN", name: "Hindi", native_name: "हिन्दी", script: "Devanagari" },
          { code: "hinglish", locale: "hi-Latn-IN", name: "Hinglish", native_name: "Hinglish", script: "Latin" },
        ])
      )
      // 2. Consent denied error state (403)
      .mockResolvedValueOnce({
        ok: false,
        status: 403,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({
          error_code: "VOICE_CONSENT_REQUIRED",
          message: "Explicit VOICE_PROCESSING consent is required",
        }),
      })
      // 3. Grant DPDP voice consent
      .mockResolvedValueOnce(
        jsonOk({ user_id: "u-1", consent_type: "VOICE_PROCESSING", granted: true })
      )
      // 4. Hindi voice turn with playable audio
      .mockResolvedValueOnce(
        jsonOk({
          session_id: "sess-v1",
          state: "IDLE",
          selected_language: "hi",
          detected_language: "hi",
          original_transcript: "मुझे 2500 के नीचे रनिंग शूज चाहिए",
          normalized_query: "running shoes under 2500",
          is_code_mixed: false,
          asr_provider: "local_demo",
          asr_simulated: true,
          tts_provider: "local_demo",
          tts_simulated: true,
          text_only_fallback: false,
          audio_base64: "UklGRiQAAABXQVZFZm10IBAAAAABAAEA",
          audio_mime_type: "audio/wav",
          chat_response: { intent: "PRODUCT_SEARCH", agent: "product_discovery", products: [] },
          timings_ms: { total_turnaround_ms: 48 },
          consent_verified: true,
          disclaimer: "Simulated local audio",
        })
      )
      // 5. Barge-in speech interruption
      .mockResolvedValueOnce(
        jsonOk({ session_id: "sess-v1", state: "CANCELLED", interrupted: true })
      )
      // 6. Hinglish turn with TTS failure -> text-only fallback
      .mockResolvedValueOnce(
        jsonOk({
          session_id: "sess-v1",
          state: "SPEECH_GENERATION_FAILED",
          selected_language: "hinglish",
          detected_language: "hinglish",
          original_transcript: "Bhai shoes dikhao under 2500",
          normalized_query: "show shoes under 2500",
          is_code_mixed: true,
          asr_provider: "local_demo",
          asr_simulated: true,
          tts_provider: "local_demo",
          tts_simulated: true,
          text_only_fallback: true,
          audio_base64: null,
          audio_mime_type: null,
          chat_response: { intent: "PRODUCT_SEARCH", agent: "product_discovery", products: [] },
          timings_ms: { total_turnaround_ms: 35 },
          consent_verified: true,
          disclaimer: "Text-only fallback active",
        })
      )
      // 7. Visual product search with EXIF stripping & similarity notice
      .mockResolvedValueOnce(
        jsonOk({
          media_record_id: "med-1",
          exif_stripped: true,
          width_px: 120,
          height_px: 90,
          provider: "local_demo",
          simulated: true,
          similarity_notice: "Similarity-based visual match only",
          extracted_attributes: { category: "footwear", brand: "StridePro", color: "black" },
          total_matches: 1,
          products: [
            {
              product_id: "p-1",
              variant_id: "v-1",
              merchant_id: "m-1",
              merchant_name: "Bharat Athletics",
              name: "StridePro Air Runner",
              brand: "StridePro",
              category: "footwear",
              sku: "SP-01",
              variant_name: "UK 9 Black",
              selling_price: "2199.00",
              mrp: "2999.00",
              currency: "INR",
              in_stock: true,
              available_quantity: 12,
              average_rating: "4.6",
              image_url: null,
              match_confidence: 0.86,
              match_explanation: "Matched category footwear + color black",
              add_to_cart_payload: { variant_id: "v-1", quantity: 1 },
            },
          ],
          timings_ms: { total_ms: 28 },
          retention_status: "ACTIVE",
          retention_expires_at: "2026-12-09T12:00:00Z",
        })
      );
    vi.stubGlobal("fetch", mockFetch);

    try {
      const providers = await fetchVoiceProviders();
      expect(providers.asr_simulated).toBe(true);
      const langs = await fetchVoiceLanguages();
      expect(langs.some((l) => l.code === "hinglish")).toBe(true);

      await expect(
        submitVoiceTurn({
          user_id: "u-1",
          session_id: "sess-v1",
          language: "hi",
          demo_utterance: "शूज दिखाओ",
        })
      ).rejects.toBeInstanceOf(ApiError);

      const consent = await setVoiceConsent({ user_id: "u-1", granted: true });
      expect(consent.granted).toBe(true);

      const hiTurn = await submitVoiceTurn({
        user_id: "u-1",
        session_id: "sess-v1",
        language: "hi",
        demo_utterance: "मुझे 2500 के नीचे रनिंग शूज चाहिए",
      });
      expect(hiTurn.detected_language).toBe("hi");
      expect(hiTurn.audio_base64).toBeTruthy();

      const intr = await interruptVoiceSession("sess-v1", {
        user_id: "u-1",
        reason: "user_barge_in",
      });
      expect(intr.interrupted).toBe(true);
      expect(intr.state).toBe("CANCELLED");

      const fallbackTurn = await submitVoiceTurn({
        user_id: "u-1",
        session_id: "sess-v1",
        language: "hinglish",
        demo_utterance: "Bhai shoes dikhao under 2500",
        simulate_tts_failure: true,
      });
      expect(fallbackTurn.text_only_fallback).toBe(true);
      expect(fallbackTurn.audio_base64).toBeNull();

      const visual = await runVisualProductSearch({
        user_id: "u-1",
        session_id: "sess-v1",
        image_base64: "iVBORw0KGgoAAAANSUhEUg==",
        mime_type: "image/png",
        filename: "running_shoes.png",
        user_hint: "running shoes",
      });
      expect(visual.exif_stripped).toBe(true);
      expect(visual.simulated).toBe(true);
      expect(visual.total_matches).toBe(1);
      expect(visual.products[0]?.currency).toBe("INR");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("covers Step 9 universal cart grouping, quantity/price updates, coupon optimization, savings & fulfillment groups", async () => {
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(jsonOk({ id: "cart-1", version: 2 }))
      .mockResolvedValueOnce(jsonOk({ id: "cart-1", version: 3 }))
      .mockResolvedValueOnce(jsonOk({ id: "cart-1", version: 4 }))
      .mockResolvedValueOnce(
        jsonOk({
          currency: "INR",
          selected_coupons: [
            {
              coupon_id: "c-1",
              code: "WELCOME10",
              description: "10% off",
              scope: "CART",
              discount_type: "PERCENTAGE",
              discount_value: "10.00",
              discount_inr: "500.00",
              funding_source: "PLATFORM",
              platform_funded_inr: "500.00",
              merchant_funded_inr: "0.00",
              is_stackable: true,
              explanation: "Saved INR 500",
            },
          ],
          eligible_coupons: [],
          rejected_coupons: [
            {
              code: "EXPIRED99",
              reason_code: "COUPON_EXPIRED",
              reason_message: "Coupon EXPIRED99 has expired.",
            },
          ],
          merchant_allocations: [],
          total_discount_inr: "500.00",
          total_platform_funded_inr: "500.00",
          total_merchant_funded_inr: "0.00",
          subtotal_inr: "6000.00",
          delivery_charge_inr: "0.00",
          original_payable_inr: "6000.00",
          optimized_payable_inr: "5500.00",
          total_savings_inr: "500.00",
          combinations_evaluated: 7,
          bounded_combination_limit: 256,
          guardrail_max_discount_inr: "1800.00",
          guardrail_notes: [],
        })
      )
      .mockResolvedValueOnce(jsonOk({ id: "cart-1", version: 5 }))
      .mockResolvedValueOnce(
        jsonOk({
          valid: true,
          cart_id: "cart-1",
          cart_version: 5,
          user_id: "u-1",
          shipping_address_snapshot: {},
          merchant_groups: [
            {
              merchant_id: "m-1",
              merchant_code: "ondc",
              merchant_name: "Bharat ONDC",
              integration_type: "ONDC",
              estimated_delivery_days: "Estimated 2–4 business days (not guaranteed)",
              return_window_days: 7,
              free_delivery_threshold_inr: "799.00",
              subtotal_inr: "3000.00",
              gst_amount_inr: "457.63",
              delivery_charge_inr: "0.00",
              discount_inr: "250.00",
              payable_inr: "2750.00",
              items: [],
            },
          ],
          totals: {
            currency: "INR",
            subtotal_inr: "6000.00",
            discount_inr: "500.00",
            taxable_amount_inr: "5084.75",
            gst_amount_inr: "915.25",
            delivery_charge_inr: "0.00",
            payable_total_inr: "5500.00",
            applied_coupon_code: "WELCOME10",
            applied_coupon_codes: ["WELCOME10"],
            merchant_count: 3,
            item_count: 3,
          },
          errors: [],
          warnings: [],
          price_changes_detected: false,
        })
      )
      .mockResolvedValueOnce(
        jsonOk([
          {
            id: "fg-1",
            fulfillment_number: "MFG-0001-01",
            order_id: "ord-1",
            merchant_id: "m-1",
            merchant_name: "Bharat ONDC",
            status: "CONFIRMED",
            currency: "INR",
            subtotal_amount: "3000.00",
            discount_amount: "250.00",
            gst_amount: "457.63",
            shipping_amount: "0.00",
            payable_amount: "2750.00",
            platform_funded_discount: "250.00",
            merchant_funded_discount: "0.00",
            return_window_days: 7,
            created_at: "2026-12-09T06:00:00Z",
            updated_at: "2026-12-09T06:00:00Z",
          },
        ])
      );
    vi.stubGlobal("fetch", mockFetch);

    try {
      await updateCartItemQuantity("item-1", {
        user_id: "u-1",
        quantity: 2,
        expected_cart_version: 1,
        idempotency_key: "qty_k1",
      });
      await removeCartItem("item-2", { user_id: "u-1", expected_cart_version: 2 });
      await refreshCartPrices("u-1", 3);

      const opt = await optimizeCartCoupons("u-1", { auto_optimize: true });
      expect(opt.total_savings_inr).toBe("500.00");
      expect(opt.rejected_coupons[0]?.reason_code).toBe("COUPON_EXPIRED");

      await applyCartCoupons("u-1", { auto_optimize: true, expected_cart_version: 4 });
      const val = await validateCheckoutCart({
        user_id: "u-1",
        auto_optimize_coupons: true,
        strict_price_lock: true,
      });
      expect(val.totals.merchant_count).toBe(3);
      expect(val.totals.payable_total_inr).toBe("5500.00");

      const fgs = await fetchOrderFulfillmentGroups("ord-1", "u-1");
      expect(fgs).toHaveLength(1);
      expect(fgs[0]?.fulfillment_number).toBe("MFG-0001-01");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("covers Step 10 price-drop & restock watchdog rules, polling, price history, consent & lifecycle", async () => {
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonOk({ id: "wr-1", rule_type: "PRICE_DROP", status: "ACTIVE", target_price: "1999.00" }, 201)
      )
      .mockResolvedValueOnce(
        jsonOk([{ id: "wr-1", rule_type: "PRICE_DROP", status: "ACTIVE", target_price: "1999.00" }])
      )
      .mockResolvedValueOnce(
        jsonOk({ id: "poll-1", rules_claimed: 1, rules_processed: 1, alerts_triggered: 1 })
      )
      .mockResolvedValueOnce(
        jsonOk({
          product_id: "p-1",
          product_name: "StridePro Runner",
          current_lowest_price_inr: "1899.00",
          historical_min_price_inr: "1899.00",
          recommendation: "BUY_SIGNAL",
          points: [],
          advisory_only_notice: "Advisory only",
        })
      )
      .mockResolvedValueOnce(jsonOk({ id: "wr-1", status: "PAUSED" }))
      .mockResolvedValueOnce(jsonOk({ id: "wr-1", status: "ACTIVE" }))
      .mockResolvedValueOnce(jsonOk({ id: "wr-1", status: "CANCELLED" }))
      .mockResolvedValueOnce(
        jsonOk({ worker_running: true, auto_order_payment_auth_enabled: false })
      )
      .mockResolvedValueOnce(
        jsonOk({ user_id: "u-1", consent_type: "PRICE_ALERTS_WHATSAPP", granted: true })
      );
    vi.stubGlobal("fetch", mockFetch);

    try {
      const created = await createWatchRule({
        user_id: "u-1",
        product_id: "p-1",
        rule_type: "PRICE_DROP",
        target_price: "1999.00",
      });
      expect(created.status).toBe("ACTIVE");

      const list = await fetchWatchRules("u-1");
      expect(list).toHaveLength(1);

      const poll = await triggerWatchdogPoll();
      expect(poll.alerts_triggered).toBe(1);

      const hist = await fetchProductPriceHistory("p-1");
      expect(hist.recommendation).toBe("BUY_SIGNAL");

      expect((await pauseWatchRule("wr-1", "u-1")).status).toBe("PAUSED");
      expect((await resumeWatchRule("wr-1", "u-1")).status).toBe("ACTIVE");
      expect((await deleteWatchRule("wr-1", "u-1")).status).toBe("CANCELLED");

      const status = await fetchWatchdogStatus();
      expect(status.auto_order_payment_auth_enabled).toBe(false);

      const consent = await setWatchdogWhatsappConsent({ user_id: "u-1", granted: true });
      expect(consent.granted).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("handles Step 11 ONDC Beckn Buyer App search, select, init, explicit confirm, status, and cancel", async () => {
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonOk({
          environment: "simulator",
          protocol_version: "1.2.0",
          domain: "ONDC:RET10",
          connectivity_status: "SIMULATOR_ONLY",
          live_network_connected: false,
          simulated_sellers: [{ bpp_id: "bpp.bharat-electronics.ondc.sim", simulated: true }],
        })
      )
      .mockResolvedValueOnce(
        jsonOk(
          {
            transaction_id: "ondc-tx-1",
            lifecycle_state: "SEARCH_RECEIVED",
            simulated: true,
            sellers_queried: 3,
            sellers_responded: 3,
            offers: [
              {
                bpp_id: "bpp.bharat-electronics.ondc.sim",
                provider_id: "P-BHARAT-01",
                item_id: "var-1",
                fulfillment_id: "F-1",
                title: "Runner Shoe",
                price_inr: "2199.00",
                is_inventory_reserved: false,
                network_label: "ONDC Simulator (Local)",
                simulated: true,
              },
            ],
          },
          201
        )
      )
      .mockResolvedValueOnce(
        jsonOk({
          transaction_id: "ondc-tx-1",
          lifecycle_state: "SELECT_RECEIVED",
          grand_total_inr: "2199.00",
          has_blocking_issues: false,
          seller_quotes: [{ bpp_id: "bpp.bharat-electronics.ondc.sim", status: "QUOTED" }],
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          transaction_id: "ondc-tx-1",
          lifecycle_state: "INIT_RECEIVED",
          requires_explicit_user_confirmation: true,
          grand_total_inr: "2199.00",
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          transaction_id: "ondc-tx-1",
          lifecycle_state: "CONFIRM_RECEIVED",
          order_id: "ord-ondc-1",
          order_number: "ORD-ONDC-001",
          order_status: "CONFIRMED",
          fulfillment_groups: [
            {
              fulfillment_group_id: "fg-1",
              bpp_id: "bpp.bharat-electronics.ondc.sim",
              status: "CONFIRMED",
            },
          ],
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          transaction_id: "ondc-tx-1",
          parent_order_status: "SHIPPED",
          seller_fulfillments: [{ bpp_id: "bpp.bharat-electronics.ondc.sim", status: "DISPATCHED" }],
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          transaction_id: "ondc-tx-1",
          parent_order_status: "CANCELLED",
          cancelled_bpp_ids: ["bpp.bharat-electronics.ondc.sim"],
        })
      );
    vi.stubGlobal("fetch", mockFetch);

    try {
      const health = await fetchOndcHealth();
      expect(health.connectivity_status).toBe("SIMULATOR_ONLY");
      expect(health.live_network_connected).toBe(false);

      const search = await executeOndcSearch({ user_id: "u-1", query: "shoes" });
      expect(search.sellers_responded).toBe(3);
      expect(search.offers[0]?.is_inventory_reserved).toBe(false);

      const sel = await executeOndcSelect({
        user_id: "u-1",
        transaction_id: search.transaction_id,
        items: [
          {
            bpp_id: "bpp.bharat-electronics.ondc.sim",
            provider_id: "P-BHARAT-01",
            item_id: "var-1",
            fulfillment_id: "F-1",
            quantity: 1,
          },
        ],
      });
      expect(sel.lifecycle_state).toBe("SELECT_RECEIVED");

      const init = await executeOndcInit({
        user_id: "u-1",
        transaction_id: search.transaction_id,
      });
      expect(init.requires_explicit_user_confirmation).toBe(true);

      const conf = await executeOndcConfirm({
        user_id: "u-1",
        transaction_id: search.transaction_id,
        idempotency_key: "idem-ui-1",
        explicit_user_confirmation: true,
        confirmation_actor: "USER",
      });
      expect(conf.order_number).toBe("ORD-ONDC-001");

      const st = await executeOndcStatus({
        user_id: "u-1",
        transaction_id: search.transaction_id,
        bpp_id: "bpp.bharat-electronics.ondc.sim",
        simulate_next_state: "Order-picked-up",
      });
      expect(st.parent_order_status).toBe("SHIPPED");

      const canc = await executeOndcCancel({
        user_id: "u-1",
        transaction_id: search.transaction_id,
        bpp_id: "bpp.bharat-electronics.ondc.sim",
        explicit_user_confirmation: true,
        confirmation_actor: "USER",
        idempotency_key: "idem-canc-1",
      });
      expect(canc.parent_order_status).toBe("CANCELLED");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("handles Step 12 Native UPI Intent, Collect, return poll, webhook capture, refunds, settlements, and AutoPay boundary", async () => {
    const jsonOk = (payload: unknown, status = 200) => ({
      ok: true,
      status,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => payload,
    });
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonOk({
          default_provider: "local_sandbox",
          upi_autopay_enabled: false,
          auto_order_payment_auth_enabled: false,
          providers: [
            {
              provider_id: "local_sandbox",
              health_status: "HEALTHY",
              rupay_credit_card_on_upi: false,
              upi_autopay: false,
            },
          ],
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          upi_autopay_enabled: false,
          auto_order_payment_auth_enabled: false,
          provider_mandate_support_verified: false,
        })
      )
      .mockResolvedValueOnce(
        jsonOk(
          {
            payment_reference: "UPI-INT-1",
            upi_flow: "UPI_INTENT",
            intent_uri: "tez://upi/pay?tr=UPI-INT-1&am=1499.00&cu=INR",
            status: "PENDING",
          },
          201
        )
      )
      .mockResolvedValueOnce(
        jsonOk({
          payment_reference: "UPI-INT-1",
          client_redirect_trusted: false,
          verified_provider_status: "PENDING",
          internal_payment_status: "PENDING",
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          processing_status: "PROCESSED",
          signature_verified: true,
          payment_status: "CAPTURED",
          order_id: "ord-upi-1",
        })
      )
      .mockResolvedValueOnce(
        jsonOk({
          payment_reference: "UPI-INT-1",
          status: "CAPTURED",
          ledger_events: [{ id: "le-1", event_type: "PAYMENT_CAPTURED" }],
        })
      )
      .mockResolvedValueOnce(
        jsonOk({ id: "rf-upi-1", status: "PROCESSING", amount: "100.00" }, 201)
      )
      .mockResolvedValueOnce(
        jsonOk(
          {
            payment_reference: "UPI-COL-1",
            upi_flow: "UPI_COLLECT",
            upi_vpa_masked: "aa***v@okhdfcbank",
            status: "PENDING",
          },
          201
        )
      )
      .mockResolvedValueOnce(
        jsonOk(
          {
            id: "batch-1",
            status: "COMPLETED_WITH_EXCEPTIONS",
            matched_count: 1,
            unmatched_count: 1,
          },
          201
        )
      );
    vi.stubGlobal("fetch", mockFetch);

    try {
      const providers = await fetchPaymentProviders();
      expect(providers.upi_autopay_enabled).toBe(false);
      expect(providers.providers[0]?.rupay_credit_card_on_upi).toBe(false);

      const ap = await fetchAutoPayCapabilities();
      expect(ap.provider_mandate_support_verified).toBe(false);

      const intent = await initiateUpiIntent({
        user_id: "u-1",
        checkout_id: "chk-1",
        idempotency_key: "idem-int-1",
        upi_app: "GPAY",
        explicit_user_confirmation: true,
      });
      expect(intent.intent_uri).toContain("tez://upi/pay");

      const ret = await verifyUpiReturn("UPI-INT-1", {
        user_id: "u-1",
        client_reported_status: "SUCCESS",
      });
      expect(ret.client_redirect_trusted).toBe(false);

      const wh = await triggerUpiSandboxWebhook({
        payment_reference: "UPI-INT-1",
        user_id: "u-1",
        event_type: "payment.captured",
      });
      expect(wh.payment_status).toBe("CAPTURED");

      const rcpt = await fetchUpiPaymentReceipt("UPI-INT-1", "u-1");
      expect(rcpt.ledger_events).toHaveLength(1);

      const rf = await initiateUpiRefund("UPI-INT-1", {
        user_id: "u-1",
        amount_inr: "100.00",
        reason: "Partial refund",
        idempotency_key: "idem-rf-1",
      });
      expect(rf.status).toBe("PROCESSING");

      const col = await initiateUpiCollect({
        user_id: "u-1",
        checkout_id: "chk-2",
        vpa: "aarav@okhdfcbank",
        idempotency_key: "idem-col-1",
        explicit_user_confirmation: true,
      });
      expect(col.upi_vpa_masked).toContain("***");

      const stl = await importSettlementReport({
        report_reference: "STL-1",
        report_date: "2026-12-09",
        auto_generate_from_sandbox: true,
      });
      expect(stl.matched_count).toBe(1);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("Step 15: sends user_id ownership parameter when fetching checkout sessions", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          checkout_id: "chk-15",
          checkout_number: "CHK-015",
          user_id: "user-15",
          status: "PAID",
          order_id: "ord-15",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);
    try {
      const session = await fetchCheckoutSession("chk-15", "user-15");
      expect(session.order_id).toBe("ord-15");
      const calledUrl = String(fetchMock.mock.calls[0]?.[0] ?? "");
      expect(calledUrl).toContain("/api/v1/checkout/sessions/chk-15?user_id=user-15");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("Step 16: attaches Bearer demo session token after login and clears on logout", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            access_token: "demo.jwt.token.16",
            token_type: "Bearer",
            expires_in: 3600,
            auth_mode: "DEMO_MODE",
            is_demo_auth: true,
            disclaimer: "Demo only",
            user: {
              id: "user-16",
              full_name: "Aarav Sharma",
              email: "aarav@example.in",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            checkout_id: "chk-16",
            order_id: "ord-16",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "signed_out" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    vi.stubGlobal("fetch", fetchMock);
    setRuntimeAuthSession(null, null);
    try {
      await ensureDemoLogin("user-16");
      await fetchCheckoutSession("chk-16", "user-16");

      const secondCallHeaders = fetchMock.mock.calls[1]?.[1]?.headers as Record<
        string,
        string
      >;
      expect(secondCallHeaders.Authorization).toBe("Bearer demo.jwt.token.16");

      await logoutDemoSession();
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      setRuntimeAuthSession(null, null);
      vi.unstubAllGlobals();
    }
  });
});
