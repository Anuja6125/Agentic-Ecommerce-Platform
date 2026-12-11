import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  buildPaymentReturnUrl,
  getApiBaseUrl,
  setRuntimeApiBaseUrl,
} from "@/config/env";
import { getRuntimeAuthToken, MobileApiError, setRuntimeAuthToken } from "@/lib/api-client";
import {
  addCartItem,
  cancelOrder,
  createCheckoutSession,
  createWatchRule,
  demoLogin,
  fetchOrders,
  fetchOrderTracking,
  fetchPaymentProviders,
  fetchProductDetail,
  fetchUpiReceipt,
  fetchWatchRules,
  initiateUpiCollect,
  initiateUpiIntent,
  logoutDemoSession,
  optimizeCoupons,
  pauseWatchRule,
  runVisualSearch,
  searchCatalog,
  sendChatMessage,
  setVoiceConsent,
  submitVoiceTurn,
  triggerSandboxUpiWebhook,
  updateUserPreferences,
  validateCheckout,
  verifyUpiReturn,
} from "@/lib/commerce-api";
import { getLocaleByCode, INDIC_LOCALES } from "@/lib/indic-locales";

const MOBILE_ROOT = path.resolve(__dirname, "..");

function jsonResponse(payload: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ "content-type": "application/json" }),
    json: async () => payload,
    text: async () => JSON.stringify(payload),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  setRuntimeApiBaseUrl(null);
});

describe("Step 14 Mobile App — Foundation, Navigation & Security", () => {
  it("contains all 10 required Expo Router screens and valid deep-link scheme", () => {
    const requiredScreens = [
      "app/_layout.tsx",
      "app/index.tsx",
      "app/(tabs)/_layout.tsx",
      "app/(tabs)/chat.tsx",
      "app/(tabs)/discover.tsx",
      "app/product/[id].tsx",
      "app/(tabs)/cart.tsx",
      "app/checkout.tsx",
      "app/payment/[ref].tsx",
      "app/(tabs)/orders.tsx",
      "app/(tabs)/watchlist.tsx",
      "app/(tabs)/profile.tsx",
    ];
    for (const rel of requiredScreens) {
      expect(fs.existsSync(path.join(MOBILE_ROOT, rel))).toBe(true);
    }

    expect(buildPaymentReturnUrl("UPI-INT-123")).toBe(
      "agenticcommerce://payment-return?ref=UPI-INT-123"
    );
    expect(INDIC_LOCALES).toHaveLength(9);
    expect(getLocaleByCode("hi-Latn").label).toBe("Hinglish");
  });

  it("supports environment-based and runtime API base URL configuration with zero hardcoded secrets", () => {
    expect(getApiBaseUrl()).toMatch(/^http/);
    setRuntimeApiBaseUrl("http://192.168.1.42:8000/");
    expect(getApiBaseUrl()).toBe("http://192.168.1.42:8000");

    // Verify no webhook/provider secrets exist in mobile source files
    const srcFiles = [
      "src/config/env.ts",
      "src/lib/api-client.ts",
      "src/lib/commerce-api.ts",
    ];
    for (const rel of srcFiles) {
      const text = fs.readFileSync(path.join(MOBILE_ROOT, rel), "utf-8");
      expect(text).not.toContain("local_sandbox_demo_webhook_secret");
      expect(text).not.toContain("rzp_live_");
      expect(text).not.toContain("demo-ops-admin-key");
    }
  });
});

describe("Step 14 Mobile App — API Integration Flows", () => {
  it("handles chat, push-to-talk voice (9 Indic locales), and visual search", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          execution_id: "ex-1",
          session_id: "s-1",
          intent: "PRODUCT_SEARCH",
          agent: "product_discovery",
          mode: "deterministic_demo",
          message: "Found running shoes under ₹2,500",
          products: [{ product_id: "p-1", name: "StridePro", brand: "Campus", selling_price: "1999.00" }],
          actions: [],
          execution_status: "COMPLETED",
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({ user_id: "u-1", consent_type: "VOICE_PROCESSING", granted: true })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          session_id: "vs-1",
          state: "IDLE",
          selected_language: "hi-Latn",
          detected_language: "hi-Latn",
          original_transcript: "running shoes under 2500",
          normalized_query: "running shoes under 2500",
          asr_provider: "local_demo",
          asr_simulated: true,
          tts_provider: "none",
          tts_simulated: true,
          audio_base64: null,
          text_only_fallback: true,
          consent_verified: true,
          disclaimer: "Local simulator",
          chat_response: { execution_id: "ex-2", message: "Matched", products: [] },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          media_record_id: "m-1",
          provider: "local_demo",
          simulated: true,
          similarity_notice: "Local simulator",
          extracted_attributes: { search_query: "running shoes" },
          total_matches: 1,
          products: [{ product_id: "p-1", name: "StridePro", brand: "Campus", selling_price: "1999.00" }],
        })
      );
    vi.stubGlobal("fetch", mockFetch);

    const chat = await sendChatMessage({
      user_id: "u-1",
      session_id: "s-1",
      message: "running shoes under 2500",
      language: "en",
    });
    expect(chat.intent).toBe("PRODUCT_SEARCH");
    expect(chat.products).toHaveLength(1);

    const consent = await setVoiceConsent({ user_id: "u-1", granted: true });
    expect(consent.granted).toBe(true);

    const voice = await submitVoiceTurn({
      user_id: "u-1",
      session_id: "s-1",
      language: "hi-Latn",
      demo_utterance: "running shoes under 2500",
    });
    expect(voice.asr_simulated).toBe(true);

    const vis = await runVisualSearch({
      user_id: "u-1",
      image_base64: "iVBORw0KGgo=",
      mime_type: "image/png",
    });
    expect(vis.products).toHaveLength(1);
  });

  it("handles product discovery, multi-merchant cart, checkout confirmation, UPI Intent/Collect, and receipt status", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          query: "shoes",
          total: 2,
          search_mode: "hybrid",
          fallback_disclosure: null,
          items: [
            { product_id: "p-1", name: "StridePro", brand: "Campus", lowest_price_inr: "1999.00", in_stock: true },
          ],
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          product_id: "p-1",
          name: "StridePro",
          brand: "Campus",
          offers: [
            { variant_id: "v-1", merchant_id: "m-1", merchant_name: "Bharat Electronics", selling_price: "1999.00", in_stock: true },
            { variant_id: "v-1", merchant_id: "m-2", merchant_name: "DesiStyle D2C", selling_price: "2049.00", in_stock: true },
          ],
        })
      )
      .mockResolvedValueOnce(jsonResponse({ id: "cart-1" }, 201))
      .mockResolvedValueOnce(
        jsonResponse({
          valid: true,
          cart_id: "cart-1",
          cart_version: 2,
          price_changes_detected: false,
          errors: [],
          merchant_groups: [
            { merchant_id: "m-1", merchant_name: "Bharat Electronics", items: [] },
            { merchant_id: "m-2", merchant_name: "DesiStyle D2C", items: [] },
          ],
          totals: { payable_total_inr: "3848.00", subtotal_inr: "4048.00", gst_amount_inr: "430.00", discount_inr: "200.00", delivery_charge_inr: "0.00" },
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({ total_savings_inr: "200.00", combinations_evaluated: 4, selected_coupons: [], rejected_coupons: [] })
      )
      .mockResolvedValueOnce(
        jsonResponse({ checkout_id: "chk-1", checkout_number: "CHK-001", status: "AWAITING_CONFIRMATION", total_amount: "3848.00" }, 201)
      )
      .mockResolvedValueOnce(
        jsonResponse({ default_provider: "local_sandbox", upi_autopay_enabled: false, providers: [] })
      )
      .mockResolvedValueOnce(
        jsonResponse({ payment_reference: "UPI-INT-1", upi_flow: "UPI_INTENT", intent_uri: "tez://upi/pay?am=3848.00", status: "PENDING" }, 201)
      )
      .mockResolvedValueOnce(
        jsonResponse({ payment_reference: "UPI-INT-1", client_redirect_trusted: false, verified_provider_status: "PENDING", internal_payment_status: "PENDING" })
      )
      .mockResolvedValueOnce(
        jsonResponse({ processing_status: "PROCESSED", signature_verified: true, payment_status: "CAPTURED", order_id: "ord-1", order_number: "ORD-001" })
      )
      .mockResolvedValueOnce(
        jsonResponse({ payment_reference: "UPI-INT-1", status: "CAPTURED", order_number: "ORD-001", ledger_events: [{ id: "e-1", event_type: "PAYMENT_CAPTURED" }] })
      )
      .mockResolvedValueOnce(
        jsonResponse({ payment_reference: "UPI-COL-1", upi_flow: "UPI_COLLECT", upi_vpa_masked: "aa***a@okhdfcbank", status: "PENDING" }, 201)
      );
    vi.stubGlobal("fetch", mockFetch);

    const cat = await searchCatalog({ q: "shoes" });
    expect(cat.items).toHaveLength(1);

    const detail = await fetchProductDetail("p-1");
    expect(detail.offers).toHaveLength(2);

    await addCartItem({ user_id: "u-1", merchant_id: "m-1", product_variant_id: "v-1", quantity: 1 });

    const val = await validateCheckout({ user_id: "u-1" });
    expect(val.merchant_groups).toHaveLength(2);
    expect(val.totals.payable_total_inr).toBe("3848.00");

    const opt = await optimizeCoupons("u-1");
    expect(opt.total_savings_inr).toBe("200.00");

    const snap = await createCheckoutSession({ user_id: "u-1", idempotency_key: "chk-k1" });
    expect(snap.status).toBe("AWAITING_CONFIRMATION");

    const prov = await fetchPaymentProviders();
    expect(prov.upi_autopay_enabled).toBe(false);

    const intent = await initiateUpiIntent({
      user_id: "u-1",
      checkout_id: "chk-1",
      idempotency_key: "upi-k1",
      upi_app: "GPAY",
      explicit_user_confirmation: true,
    });
    expect(intent.intent_uri).toContain("tez://upi/pay");

    const ret = await verifyUpiReturn("UPI-INT-1", "u-1");
    expect(ret.client_redirect_trusted).toBe(false);

    const wh = await triggerSandboxUpiWebhook({
      payment_reference: "UPI-INT-1",
      user_id: "u-1",
      event_type: "payment.captured",
    });
    expect(wh.payment_status).toBe("CAPTURED");

    const rcpt = await fetchUpiReceipt("UPI-INT-1", "u-1");
    expect(rcpt.order_number).toBe("ORD-001");

    const col = await initiateUpiCollect({
      user_id: "u-1",
      checkout_id: "chk-1",
      vpa: "aarav.sharma@okhdfcbank",
      idempotency_key: "col-k1",
      explicit_user_confirmation: true,
    });
    expect(col.upi_vpa_masked).toContain("***");
  });

  it("handles orders, tracking, watchlist, and preference updates", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ total: 1, orders: [{ id: "ord-1", order_number: "ORD-001", status: "CONFIRMED" }] }))
      .mockResolvedValueOnce(jsonResponse({ order_id: "ord-1", order_status: "CONFIRMED", simulated: true, shipments: [], timeline: [] }))
      .mockResolvedValueOnce(jsonResponse({ order_status: "CANCELLED", refundable_amount: "1999.00" }))
      .mockResolvedValueOnce(jsonResponse({ id: "wr-1", status: "ACTIVE", rule_type: "PRICE_DROP" }, 201))
      .mockResolvedValueOnce(jsonResponse([{ id: "wr-1", status: "ACTIVE" }]))
      .mockResolvedValueOnce(jsonResponse({ id: "wr-1", status: "PAUSED" }))
      .mockResolvedValueOnce(jsonResponse({ id: "pref-1", shoe_size: "UK 9", preferred_language: "hi" }));
    vi.stubGlobal("fetch", mockFetch);

    expect((await fetchOrders("u-1")).total).toBe(1);
    expect((await fetchOrderTracking("ord-1", "u-1")).simulated).toBe(true);
    expect((await cancelOrder("ord-1", { user_id: "u-1", reason: "Changed mind", idempotency_key: "c-1" })).order_status).toBe("CANCELLED");

    const created = await createWatchRule({ user_id: "u-1", product_id: "p-1", rule_type: "PRICE_DROP", target_price: "1500.00" });
    expect(created.status).toBe("ACTIVE");
    expect(await fetchWatchRules("u-1")).toHaveLength(1);
    expect((await pauseWatchRule("wr-1", "u-1")).status).toBe("PAUSED");

    const pref = await updateUserPreferences("u-1", { shoe_size: "UK 9", preferred_language: "hi" });
    expect(pref.shoe_size).toBe("UK 9");
  });
});

describe("Step 14 Mobile App — Error, Expired Session & Network Loss Handling", () => {
  it("classifies expired checkout sessions and API errors cleanly", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          { error_code: "CHECKOUT_EXPIRED", message: "Checkout snapshot expired." },
          409
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { error_code: "GUARDRAIL_VIOLATION", message: "Explicit USER confirmation required." },
          422
        )
      );
    vi.stubGlobal("fetch", mockFetch);

    await expect(
      initiateUpiIntent({
        user_id: "u-1",
        checkout_id: "chk-expired",
        idempotency_key: "exp-1",
        explicit_user_confirmation: true,
      })
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof MobileApiError &&
        err.status === 409 &&
        err.isExpiredSession === true &&
        err.errorCode === "CHECKOUT_EXPIRED"
      );
    });

    await expect(
      initiateUpiIntent({
        user_id: "u-1",
        checkout_id: "chk-1",
        idempotency_key: "blk-1",
        explicit_user_confirmation: false,
      })
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof MobileApiError &&
        err.status === 422 &&
        err.errorCode === "GUARDRAIL_VIOLATION"
      );
    });
  });

  it("handles interrupted network connections and request timeouts gracefully", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValueOnce(new TypeError("Network request failed"))
    );
    await expect(searchCatalog({ q: "shoes" })).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof MobileApiError &&
        err.isNetworkError === true &&
        err.errorCode === "NETWORK_UNAVAILABLE"
      );
    });

    const abortErr = new Error("Aborted");
    abortErr.name = "AbortError";
    vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(abortErr));
    await expect(searchCatalog({ q: "shoes" })).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof MobileApiError &&
        err.isNetworkError === true &&
        err.errorCode === "REQUEST_TIMEOUT"
      );
    });
  });

  it("Step 15: keeps schema field parity and tab focus sync across mobile screens", () => {
    const typesSrc = fs.readFileSync(
      path.join(MOBILE_ROOT, "src/types/api.ts"),
      "utf-8"
    );
    expect(typesSrc).toContain("normalized_comparison_fields");
    expect(typesSrc).not.toContain("normalized_attributes");

    for (const rel of [
      "app/(tabs)/cart.tsx",
      "app/(tabs)/orders.tsx",
      "app/(tabs)/watchlist.tsx",
    ]) {
      const src = fs.readFileSync(path.join(MOBILE_ROOT, rel), "utf-8");
      expect(src).toContain("useFocusEffect");
    }

    const ordersSrc = fs.readFileSync(
      path.join(MOBILE_ROOT, "app/(tabs)/orders.tsx"),
      "utf-8"
    );
    expect(ordersSrc).toContain("key={s.id}");
    expect(ordersSrc).not.toContain("s.shipment_id");

    const checkoutSrc = fs.readFileSync(
      path.join(MOBILE_ROOT, "app/checkout.tsx"),
      "utf-8"
    );
    expect(checkoutSrc).toContain("Please enter a valid UPI ID / VPA");
  });

  it("Step 16: attaches Bearer demo session token across mobile API requests", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          access_token: "mob.jwt.token.16",
          token_type: "Bearer",
          expires_in: 3600,
          auth_mode: "DEMO_MODE",
          is_demo_auth: true,
          user: { id: "u-mob-16", full_name: "Aarav", email: "a@b.in" },
        })
      )
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ status: "signed_out" }));
    vi.stubGlobal("fetch", fetchMock);
    setRuntimeAuthToken(null);
    try {
      const login = await demoLogin("u-mob-16");
      setRuntimeAuthToken(login.access_token);
      expect(getRuntimeAuthToken()).toBe("mob.jwt.token.16");

      await fetchOrders("u-mob-16");
      const reqHeaders = fetchMock.mock.calls[1]?.[1]?.headers as Record<
        string,
        string
      >;
      expect(reqHeaders.Authorization).toBe("Bearer mob.jwt.token.16");

      await logoutDemoSession();
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      setRuntimeAuthToken(null);
      vi.unstubAllGlobals();
    }
  });
});
