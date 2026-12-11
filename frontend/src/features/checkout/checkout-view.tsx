"use client";

import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  Loader2,
  Minus,
  PackageCheck,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Store,
  Tag,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  applyCartCoupons,
  cancelCheckoutSession,
  confirmCheckoutSession,
  createCheckoutSession,
  fetchCheckoutSession,
  optimizeCartCoupons,
  refreshCartPrices,
  removeCartItem,
  triggerSandboxWebhook,
  updateCartItemQuantity,
  validateCheckoutCart,
} from "@/features/checkout/api";
import { fetchDemoUsers } from "@/features/commerce/api";
import {
  fetchAutoPayCapabilities,
  fetchPaymentProviders,
  fetchUpiPaymentReceipt,
  initiateUpiCollect,
  initiateUpiIntent,
  triggerUpiSandboxWebhook,
  verifyUpiReturn,
} from "@/features/payments/api";
import { ApiError } from "@/lib/api-client";
import { ensureDemoLogin } from "@/lib/auth";
import type {
  AutoPayCapabilitiesResponse,
  CheckoutSessionResponse,
  CheckoutValidationResponse,
  CouponOptimizationResult,
  DemoUserSummary,
  PaymentProvidersListResponse,
  PaymentReceiptResponse,
  ProviderWebhookResponse,
  SandboxWebhookResponse,
  UpiAppChoice,
  UpiPaymentInitiationResponse,
  UpiReturnResponse,
} from "@/types/api";

function makeKey(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().slice(0, 12)
      : Math.random().toString(36).slice(2, 14);
  return `${prefix}_${rand}`;
}

export function CheckoutView() {
  const [users, setUsers] = useState<DemoUserSummary[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string>("");
  const [couponCode, setCouponCode] = useState("");
  const [autoOptimize, setAutoOptimize] = useState(true);
  const [optimization, setOptimization] =
    useState<CouponOptimizationResult | null>(null);
  const [validation, setValidation] =
    useState<CheckoutValidationResponse | null>(null);
  const [session, setSession] = useState<CheckoutSessionResponse | null>(null);
  const [webhookLog, setWebhookLog] = useState<SandboxWebhookResponse | null>(
    null
  );
  const [lastWebhookEventId, setLastWebhookEventId] = useState<string | null>(
    null
  );

  const [explicitChecked, setExplicitChecked] = useState(false);
  const [simulatedOutcome, setSimulatedOutcome] = useState<
    "SUCCESS" | "PENDING" | "FAILED"
  >("SUCCESS");
  const [maskedVpa, setMaskedVpa] = useState("aa***@okhdfcbank");
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);

  // Step 12: Native UPI Payment Engine state (zero secrets in browser)
  const [providersInfo, setProvidersInfo] =
    useState<PaymentProvidersListResponse | null>(null);
  const [autoPayInfo, setAutoPayInfo] =
    useState<AutoPayCapabilitiesResponse | null>(null);
  const [paymentMode, setPaymentMode] = useState<
    "UPI_INTENT" | "UPI_COLLECT" | "LEGACY_SANDBOX"
  >("UPI_INTENT");
  const [selectedUpiApp, setSelectedUpiApp] = useState<UpiAppChoice>("GPAY");
  const [collectVpa, setCollectVpa] = useState("aarav.sharma@okhdfcbank");
  const [upiPayment, setUpiPayment] =
    useState<UpiPaymentInitiationResponse | null>(null);
  const [upiReceipt, setUpiReceipt] = useState<PaymentReceiptResponse | null>(
    null
  );
  const [upiReturnCheck, setUpiReturnCheck] =
    useState<UpiReturnResponse | null>(null);
  const [upiWebhookRes, setUpiWebhookRes] =
    useState<ProviderWebhookResponse | null>(null);
  const [lastUpiEventId, setLastUpiEventId] = useState<string | null>(null);

  const [isLoading, setIsLoading] = useState(false);
  const [isMutating, setIsMutating] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchDemoUsers()
      .then((fetched) => {
        if (!active) return;
        setUsers(fetched);
        const first = fetched[0];
        if (first) setSelectedUserId(first.id);
      })
      .catch((err) => {
        if (!active) return;
        setErrorMessage(
          err instanceof Error
            ? `Failed to load shoppers: ${err.message}`
            : "Failed to load shoppers."
        );
      });
    fetchPaymentProviders()
      .then((p) => {
        if (active) setProvidersInfo(p);
      })
      .catch(() => {});
    fetchAutoPayCapabilities()
      .then((ap) => {
        if (active) setAutoPayInfo(ap);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const runValidation = useCallback(
    async (opts?: { autoOpt?: boolean; codes?: string[] }) => {
      if (!selectedUserId) return;
      setIsLoading(true);
      setErrorMessage(null);
      const useAuto = opts?.autoOpt ?? autoOptimize;
      const parsedCodes =
        opts?.codes ??
        couponCode
          .split(",")
          .map((c) => c.trim().toUpperCase())
          .filter(Boolean);
      try {
        await ensureDemoLogin(selectedUserId);
        const res = await validateCheckoutCart({
          user_id: selectedUserId,
          coupon_codes: parsedCodes.length > 0 ? parsedCodes : null,
          auto_optimize_coupons: useAuto,
        });
        setValidation(res);
        setOptimization(res.coupon_optimization ?? null);
      } catch (err) {
        setValidation(null);
        setOptimization(null);
        if (err instanceof ApiError) {
          const msg =
            typeof err.payload === "object" &&
            err.payload !== null &&
            "message" in err.payload
              ? String((err.payload as { message: string }).message)
              : err.message;
          setErrorMessage(msg);
        } else {
          setErrorMessage(
            err instanceof Error ? err.message : "Validation failed."
          );
        }
      } finally {
        setIsLoading(false);
      }
    },
    [selectedUserId, couponCode, autoOptimize]
  );

  async function handleQuantityChange(itemId: string, nextQty: number) {
    if (!selectedUserId || !validation || nextQty < 1 || nextQty > 50) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await updateCartItemQuantity(itemId, {
        user_id: selectedUserId,
        quantity: nextQty,
        expected_cart_version: validation.cart_version,
        idempotency_key: makeKey("ui_qty"),
      });
      await runValidation();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Quantity update failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleRemoveItem(itemId: string) {
    if (!selectedUserId || !validation) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await removeCartItem(itemId, {
        user_id: selectedUserId,
        expected_cart_version: validation.cart_version,
        idempotency_key: makeKey("ui_rem"),
      });
      await runValidation();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to remove item."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleRefreshPrices() {
    if (!selectedUserId || !validation) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      await refreshCartPrices(selectedUserId, validation.cart_version);
      await runValidation();
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to refresh prices."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleOptimizeAndApplyCoupons() {
    if (!selectedUserId || !validation) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      const opt = await optimizeCartCoupons(selectedUserId, {
        auto_optimize: true,
      });
      setOptimization(opt);
      setAutoOptimize(true);
      await applyCartCoupons(selectedUserId, {
        auto_optimize: true,
        expected_cart_version: validation.cart_version,
        idempotency_key: makeKey("ui_cpn"),
      });
      await runValidation({ autoOpt: true, codes: [] });
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Coupon optimization failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  useEffect(() => {
    setSession(null);
    setWebhookLog(null);
    setExplicitChecked(false);
    if (selectedUserId) {
      void runValidation();
    }
  }, [selectedUserId, runValidation]);

  useEffect(() => {
    if (!session || session.status !== "AWAITING_CONFIRMATION") {
      setSecondsLeft(null);
      return;
    }
    const updateTimer = () => {
      const diff = Math.max(
        0,
        Math.floor((new Date(session.expires_at).getTime() - Date.now()) / 1000)
      );
      setSecondsLeft(diff);
    };
    updateTimer();
    const id = setInterval(updateTimer, 1000);
    return () => clearInterval(id);
  }, [session]);

  async function handleCreateSnapshot() {
    if (!selectedUserId) return;
    setIsMutating(true);
    setErrorMessage(null);
    setWebhookLog(null);
    try {
      const parsedCodes = couponCode
        .split(",")
        .map((c) => c.trim().toUpperCase())
        .filter(Boolean);
      const created = await createCheckoutSession({
        user_id: selectedUserId,
        coupon_codes: parsedCodes.length > 0 ? parsedCodes : null,
        auto_optimize_coupons: autoOptimize,
        idempotency_key: makeKey("ui_chk"),
      });
      setSession(created);
      setExplicitChecked(false);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError
          ? `Checkout creation failed (${err.status}): ${JSON.stringify(err.payload)}`
          : err instanceof Error
            ? err.message
            : "Failed to create checkout snapshot."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleConfirmOrder() {
    if (!session || !selectedUserId || !explicitChecked) return;
    if (paymentMode === "UPI_COLLECT") {
      const cleanedVpa = collectVpa.trim();
      if (!/^[a-zA-Z0-9._-]{2,}@[a-zA-Z0-9]{2,}$/.test(cleanedVpa)) {
        setErrorMessage(
          "Please enter a valid UPI ID / VPA (for example, name@okhdfcbank)."
        );
        return;
      }
    }
    setIsMutating(true);
    setErrorMessage(null);
    setUpiReturnCheck(null);
    setUpiWebhookRes(null);
    try {
      if (paymentMode === "UPI_INTENT") {
        const res = await initiateUpiIntent({
          user_id: selectedUserId,
          checkout_id: session.checkout_id,
          idempotency_key: makeKey("upi_int"),
          provider: "local_sandbox",
          upi_app: selectedUpiApp,
          expected_amount_inr: session.total_amount,
          explicit_user_confirmation: true,
          confirmation_actor: "USER",
        });
        setUpiPayment(res);
        const [refreshedSession, receipt] = await Promise.all([
          fetchCheckoutSession(session.checkout_id, selectedUserId),
          fetchUpiPaymentReceipt(res.payment_reference, selectedUserId),
        ]);
        setSession(refreshedSession);
        setUpiReceipt(receipt);
      } else if (paymentMode === "UPI_COLLECT") {
        const res = await initiateUpiCollect({
          user_id: selectedUserId,
          checkout_id: session.checkout_id,
          vpa: collectVpa.trim(),
          idempotency_key: makeKey("upi_col"),
          provider: "local_sandbox",
          expected_amount_inr: session.total_amount,
          explicit_user_confirmation: true,
          confirmation_actor: "USER",
        });
        setUpiPayment(res);
        const [refreshedSession, receipt] = await Promise.all([
          fetchCheckoutSession(session.checkout_id, selectedUserId),
          fetchUpiPaymentReceipt(res.payment_reference, selectedUserId),
        ]);
        setSession(refreshedSession);
        setUpiReceipt(receipt);
      } else {
        const confirmed = await confirmCheckoutSession(session.checkout_id, {
          user_id: selectedUserId,
          explicit_user_confirmation: true,
          confirmation_actor: "USER",
          idempotency_key: makeKey("ui_conf"),
          payment_method: "UPI",
          upi_vpa_masked: maskedVpa.trim() || null,
          simulated_outcome: simulatedOutcome,
        });
        setSession(confirmed);
      }
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError
          ? `Payment initiation rejected (${err.status}): ${JSON.stringify(err.payload)}`
          : err instanceof Error
            ? err.message
            : "Confirmation failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleVerifyUpiReturn() {
    if (!upiPayment || !selectedUserId) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      const ret = await verifyUpiReturn(upiPayment.payment_reference, {
        user_id: selectedUserId,
        client_reported_status: "SUCCESS",
      });
      setUpiReturnCheck(ret);
      const [refreshedSession, receipt] = await Promise.all([
        session
          ? fetchCheckoutSession(session.checkout_id, selectedUserId)
          : Promise.resolve(null),
        fetchUpiPaymentReceipt(upiPayment.payment_reference, selectedUserId),
      ]);
      if (refreshedSession) {
        setSession(refreshedSession);
      }
      setUpiReceipt(receipt);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Return status verification failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleUpiSandboxWebhook(
    eventType: "payment.captured" | "payment.failed" | "payment.expired",
    replay = false
  ) {
    if (!upiPayment || !selectedUserId || !session) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      const eventId =
        replay && lastUpiEventId ? lastUpiEventId : makeKey("upi_evt");
      const res = await triggerUpiSandboxWebhook({
        payment_reference: upiPayment.payment_reference,
        user_id: selectedUserId,
        event_type: eventType,
        event_id: eventId,
      });
      setLastUpiEventId(eventId);
      setUpiWebhookRes(res);
      const [refreshedSession, receipt] = await Promise.all([
        fetchCheckoutSession(session.checkout_id, selectedUserId),
        fetchUpiPaymentReceipt(upiPayment.payment_reference, selectedUserId),
      ]);
      setSession(refreshedSession);
      setUpiReceipt(receipt);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Webhook verification failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleCancelCheckout() {
    if (!session || !selectedUserId) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      const cancelled = await cancelCheckoutSession(session.checkout_id, {
        user_id: selectedUserId,
        reason: "Cancelled by shopper in Checkout UI",
        idempotency_key: makeKey("ui_cancel"),
      });
      setSession(cancelled);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to cancel checkout."
      );
    } finally {
      setIsMutating(false);
    }
  }

  async function handleSimulateWebhook(
    eventType: "payment.captured" | "payment.failed",
    replayPrevious = false
  ) {
    if (!session?.payment_reference) return;
    setIsMutating(true);
    setErrorMessage(null);
    try {
      const evtId =
        replayPrevious && lastWebhookEventId
          ? lastWebhookEventId
          : makeKey("ui_wh");
      const whRes = await triggerSandboxWebhook({
        event_id: evtId,
        event_type: eventType,
        payment_reference: session.payment_reference,
        failure_reason:
          eventType === "payment.failed"
            ? "Simulated webhook failure from Checkout UI"
            : null,
      });
      setLastWebhookEventId(evtId);
      setWebhookLog(whRes);
      const updated = await fetchCheckoutSession(session.checkout_id);
      setSession(updated);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Sandbox webhook failed."
      );
    } finally {
      setIsMutating(false);
    }
  }

  const groups =
    session?.snapshot.merchant_groups ?? validation?.merchant_groups ?? [];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2 text-xl">
                <ShieldCheck className="h-5 w-5 text-primary" />
                Deterministic Checkout & Local Payment Sandbox
              </CardTitle>
              <CardDescription>
                Live PostgreSQL price/stock revalidation, immutable INR snapshot
                with expiry, explicit shopper confirmation guardrail, and
                idempotent sandbox payment webhooks.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {users.length > 0 && (
                <select
                  aria-label="Shopper account"
                  value={selectedUserId}
                  onChange={(e) => setSelectedUserId(e.target.value)}
                  className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
                >
                  {users.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.full_name}
                    </option>
                  ))}
                </select>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={isLoading || !selectedUserId}
                onClick={() => void runValidation()}
              >
                {isLoading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                Revalidate Cart
              </Button>
            </div>
          </div>

          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900">
            <strong>LOCAL SANDBOX MODE ONLY:</strong> Payments are simulated
            locally. No real UPI, Razorpay, Cashfree, or NPCI transactions are
            executed, and no UPI PINs or card numbers are ever collected.
          </div>
        </CardHeader>
      </Card>

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      {/* Validation Errors & Price Change Warnings */}
      {validation && validation.errors.length > 0 && (
        <Card className="border-destructive/40">
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm text-destructive">
              <XCircle className="h-4 w-4" />
              Checkout Validation Errors
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-1 text-xs text-destructive">
            {validation.errors.map((e, idx) => (
              <p key={`${e.code}-${idx}`}>
                <strong>{e.code}:</strong> {e.message}
              </p>
            ))}
          </CardContent>
        </Card>
      )}

      {validation && validation.warnings.length > 0 && (
        <Card className="border-amber-500/40 bg-amber-50/50">
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm text-amber-800">
              <AlertTriangle className="h-4 w-4" />
              Price / Offer Updates Detected
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-2 text-xs text-amber-900">
            <div className="space-y-1">
              {validation.warnings.map((w, idx) => (
                <p key={`${w.code}-${idx}`}>{w.message}</p>
              ))}
            </div>
            {validation.price_changes_detected && !session && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={isMutating}
                onClick={() => void handleRefreshPrices()}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Acknowledge &amp; Refresh Cart Prices
              </Button>
            )}
          </CardContent>
        </Card>
      )}

      {/* Empty Cart Prompt */}
      {!isLoading && !validation && !session && (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <p className="text-sm font-medium">
              No active cart found for this shopper yet.
            </p>
            <p className="text-xs text-muted-foreground">
              Add real products from the Catalog or via the AI Shopping
              Assistant to begin deterministic checkout.
            </p>
            <div className="flex gap-2">
              <Link href="/catalog">
                <Button size="sm">Browse Catalog</Button>
              </Link>
              <Link href="/">
                <Button size="sm" variant="outline">
                  Open AI Assistant
                </Button>
              </Link>
            </div>
          </CardContent>
        </Card>
      )}

      {(validation || session) && (
        <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
          {/* Multi-Merchant Order Summary */}
          <div className="space-y-4">
            {groups.map((grp) => (
              <Card key={grp.merchant_id}>
                <CardHeader className="pb-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="flex items-center gap-2 text-sm">
                      <Store className="h-4 w-4 text-primary" />
                      {grp.merchant_name}
                      <Badge variant="outline" className="text-[10px]">
                        {grp.integration_type}
                      </Badge>
                    </CardTitle>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <span>{grp.estimated_delivery_days}</span>
                      {grp.return_window_days !== undefined && (
                        <Badge variant="secondary" className="text-[10px]">
                          {grp.return_window_days}-day return policy
                        </Badge>
                      )}
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  {grp.items.map((item) => (
                    <div
                      key={item.cart_item_id}
                      className="flex flex-wrap items-center justify-between gap-2 border-b pb-2 last:border-0 last:pb-0"
                    >
                      <div>
                        <p className="font-semibold">{item.product_name}</p>
                        <p className="text-muted-foreground">
                          {item.variant_name} · SKU {item.sku} · Qty{" "}
                          {item.quantity} · Stock: {item.available_stock}
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          Taxable: ₹{item.taxable_amount_inr} + GST (
                          {item.gst_rate_pct}%{" "}
                          {item.gst_inclusive ? "incl." : "excl."}): ₹
                          {item.gst_amount_inr}
                          {item.cgst_amount_inr && item.sgst_amount_inr
                            ? ` (CGST ₹${item.cgst_amount_inr} + SGST ₹${item.sgst_amount_inr})`
                            : ""}
                        </p>
                        {item.price_changed && (
                          <Badge variant="secondary" className="mt-1 text-[10px]">
                            Price updated: ₹{item.cart_snapshot_price_inr} → ₹
                            {item.live_unit_price_inr}
                          </Badge>
                        )}
                      </div>
                      <div className="flex items-center gap-3">
                        {!session && (
                          <div className="flex items-center gap-1">
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              aria-label={`Decrease quantity for ${item.product_name}`}
                              disabled={isMutating || item.quantity <= 1}
                              onClick={() =>
                                void handleQuantityChange(
                                  item.cart_item_id,
                                  item.quantity - 1
                                )
                              }
                            >
                              <Minus className="h-3 w-3" />
                            </Button>
                            <span className="w-6 text-center font-mono">
                              {item.quantity}
                            </span>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              aria-label={`Increase quantity for ${item.product_name}`}
                              disabled={
                                isMutating ||
                                item.quantity >= item.available_stock
                              }
                              onClick={() =>
                                void handleQuantityChange(
                                  item.cart_item_id,
                                  item.quantity + 1
                                )
                              }
                            >
                              <Plus className="h-3 w-3" />
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              aria-label={`Remove ${item.product_name}`}
                              disabled={isMutating}
                              onClick={() =>
                                void handleRemoveItem(item.cart_item_id)
                              }
                            >
                              <Trash2 className="h-3.5 w-3.5 text-destructive" />
                            </Button>
                          </div>
                        )}
                        <div className="text-right">
                          <p className="text-sm font-bold">
                            ₹{item.line_total_inr}
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            ₹{item.live_unit_price_inr} × {item.quantity}
                          </p>
                        </div>
                      </div>
                    </div>
                  ))}
                  <div className="flex flex-wrap justify-between gap-2 rounded bg-muted/40 px-2.5 py-1.5 text-[11px]">
                    <span>Merchant Subtotal: ₹{grp.subtotal_inr}</span>
                    {grp.discount_inr && Number(grp.discount_inr) > 0 && (
                      <span className="text-emerald-700">
                        Discount: -₹{grp.discount_inr}
                      </span>
                    )}
                    <span>
                      Shipping:{" "}
                      {Number(grp.delivery_charge_inr) === 0
                        ? "FREE"
                        : `₹${grp.delivery_charge_inr} (Free ≥ ₹${grp.free_delivery_threshold_inr})`}
                    </span>
                    {grp.payable_inr && (
                      <span className="font-semibold">
                        Group Payable: ₹{grp.payable_inr}
                      </span>
                    )}
                  </div>
                </CardContent>
              </Card>
            ))}

            {/* Order Confirmed Banner */}
            {session?.status === "PAID" && session.order_id && (
              <Card className="border-emerald-500/40 bg-emerald-50/70">
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center gap-2 text-base text-emerald-800">
                    <PackageCheck className="h-5 w-5" />
                    Order Confirmed & Created!
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs text-emerald-900">
                  <p>
                    <strong>Order Number:</strong> {session.order_number}
                  </p>
                  <p className="font-mono">
                    <strong>Order ID:</strong> {session.order_id}
                  </p>
                  <p>
                    <strong>Sandbox Payment Ref:</strong>{" "}
                    {session.payment_reference} ({session.payment_status})
                  </p>
                  <p>
                    <strong>Locked Payable Paid:</strong> ₹
                    {session.total_amount} INR
                  </p>
                  {session.fulfillment_groups &&
                    session.fulfillment_groups.length > 0 && (
                      <div className="mt-3 space-y-2 border-t border-emerald-500/30 pt-2">
                        <p className="font-semibold">
                          Split Merchant Fulfillment Groups (
                          {session.fulfillment_groups.length})
                        </p>
                        {session.fulfillment_groups.map((fg) => (
                          <div
                            key={fg.id}
                            className="flex flex-wrap items-center justify-between gap-2 rounded bg-white/80 px-2.5 py-1.5 text-[11px] text-foreground"
                          >
                            <div>
                              <span className="font-mono font-semibold">
                                {fg.fulfillment_number}
                              </span>{" "}
                              · {fg.merchant_name ?? fg.merchant_id}
                              <p className="text-muted-foreground">
                                {fg.estimated_delivery_label} ·{" "}
                                {fg.return_window_days}d returns
                              </p>
                            </div>
                            <div className="text-right">
                              <Badge variant="outline">{fg.status}</Badge>
                              <p className="font-semibold">
                                ₹{fg.payable_amount} (Disc -₹
                                {fg.discount_amount})
                              </p>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  <div className="mt-3 flex flex-wrap gap-2 border-t border-emerald-500/30 pt-3">
                    <Link
                      href={`/orders/${session.order_id}?user_id=${encodeURIComponent(selectedUserId)}`}
                      className="inline-flex items-center gap-1.5 rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-emerald-800"
                    >
                      Track &amp; Manage Order →
                    </Link>
                    <Link
                      href="/orders"
                      className="inline-flex items-center gap-1.5 rounded-md border border-emerald-600/40 bg-white px-3 py-1.5 text-xs font-medium text-emerald-900 transition hover:bg-emerald-100"
                    >
                      All Orders
                    </Link>
                  </div>
                </CardContent>
              </Card>
            )}
          </div>

          {/* Right Rail: Payable Breakdown, Snapshot Lock & Explicit Confirmation */}
          <div className="space-y-4">
            <Card>
              <CardHeader className="pb-3">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-sm">INR Payment Summary</CardTitle>
                  {session && <Badge>{session.status}</Badge>}
                </div>
                {session && (
                  <p className="font-mono text-[11px] text-muted-foreground">
                    {session.checkout_number} · Cart v{session.cart_version}
                  </p>
                )}
              </CardHeader>
              <CardContent className="space-y-4 text-xs">
                {/* Coupon Input & Auto-Optimizer (before snapshot lock) */}
                {!session && (
                  <div className="space-y-2">
                    <div className="flex gap-2">
                      <input
                        type="text"
                        placeholder="Coupons e.g. WELCOME10, FREEDEL49"
                        value={couponCode}
                        onChange={(e) => {
                          setCouponCode(e.target.value);
                          setAutoOptimize(false);
                        }}
                        className="flex-1 rounded-md border bg-background px-2.5 py-1.5 uppercase"
                      />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={isLoading}
                        onClick={() =>
                          void runValidation({
                            autoOpt: false,
                            codes: couponCode
                              .split(",")
                              .map((c) => c.trim().toUpperCase())
                              .filter(Boolean),
                          })
                        }
                      >
                        Apply
                      </Button>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="w-full"
                      disabled={isMutating || isLoading}
                      onClick={() => void handleOptimizeAndApplyCoupons()}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      Auto-Optimize Best Valid Coupon Stack
                    </Button>

                    {optimization && (
                      <div className="space-y-2 rounded-md border bg-muted/20 p-2.5 text-[11px]">
                        <div className="flex items-center justify-between font-semibold text-emerald-700">
                          <span className="flex items-center gap-1">
                            <Tag className="h-3.5 w-3.5" />
                            Optimized Savings: ₹{optimization.total_savings_inr}
                          </span>
                          <span className="text-[10px] text-muted-foreground">
                            {optimization.combinations_evaluated} combos checked
                          </span>
                        </div>
                        {optimization.selected_coupons.length > 0 && (
                          <div className="space-y-1">
                            {optimization.selected_coupons.map((c) => (
                              <div
                                key={c.code}
                                className="rounded bg-emerald-50/70 px-2 py-1 text-emerald-900"
                              >
                                <span className="font-mono font-semibold">
                                  {c.code}
                                </span>{" "}
                                (-₹{c.discount_inr}) · Platform ₹
                                {c.platform_funded_inr} / Merchant ₹
                                {c.merchant_funded_inr}
                              </div>
                            ))}
                          </div>
                        )}
                        {optimization.rejected_coupons.length > 0 && (
                          <details className="text-muted-foreground">
                            <summary className="cursor-pointer font-medium">
                              Rejected / Ineligible Offers (
                              {optimization.rejected_coupons.length})
                            </summary>
                            <ul className="mt-1 space-y-1 pl-2">
                              {optimization.rejected_coupons.map((r, idx) => (
                                <li key={`${r.code}-${idx}`}>
                                  <span className="font-mono font-semibold">
                                    {r.code}
                                  </span>
                                  : {r.reason_message} ({r.reason_code})
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                      </div>
                    )}
                  </div>
                )}

                <div className="space-y-1.5 border-b pb-3">
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">Items Subtotal</span>
                    <span>
                      ₹
                      {session?.subtotal_amount ??
                        validation?.totals.subtotal_inr ??
                        "0.00"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">
                      Included GST Breakup
                    </span>
                    <span>
                      ₹
                      {session?.gst_amount ??
                        validation?.totals.gst_amount_inr ??
                        "0.00"}
                    </span>
                  </div>
                  <div className="flex justify-between text-emerald-700">
                    <span>
                      Coupon Discount{" "}
                      {(session?.coupon_code ??
                        validation?.totals.applied_coupon_code) &&
                        `(${
                          session?.coupon_code ??
                          validation?.totals.applied_coupon_code
                        })`}
                    </span>
                    <span>
                      -₹
                      {session?.discount_amount ??
                        validation?.totals.discount_inr ??
                        "0.00"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">
                      Delivery Charges
                    </span>
                    <span>
                      ₹
                      {session?.delivery_charge ??
                        validation?.totals.delivery_charge_inr ??
                        "0.00"}
                    </span>
                  </div>
                </div>

                <div className="flex justify-between text-base font-bold">
                  <span>Final Payable (INR)</span>
                  <span>
                    ₹
                    {session?.total_amount ??
                      validation?.totals.payable_total_inr ??
                      "0.00"}
                  </span>
                </div>

                {/* Step 1: Lock Immutable Snapshot */}
                {!session && validation?.valid && (
                  <Button
                    type="button"
                    className="w-full"
                    disabled={isMutating}
                    onClick={() => void handleCreateSnapshot()}
                  >
                    {isMutating && (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    )}
                    Lock Checkout Snapshot & Reserve Stock
                  </Button>
                )}

                {/* Step 2: Explicit User Confirmation */}
                {session && session.status === "AWAITING_CONFIRMATION" && (
                  <div className="space-y-3 rounded-lg border bg-muted/20 p-3">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="flex items-center gap-1 font-medium text-amber-800">
                        <Clock className="h-3.5 w-3.5" />
                        Snapshot Expiry
                      </span>
                      <span className="font-mono font-semibold">
                        {secondsLeft !== null
                          ? `${Math.floor(secondsLeft / 60)}m ${secondsLeft % 60}s`
                          : session.expires_at}
                      </span>
                    </div>

                    <div className="space-y-1">
                      <label className="font-medium text-muted-foreground">
                        Native UPI Payment Rail (No UPI PIN ever requested)
                      </label>
                      <select
                        aria-label="UPI payment mode"
                        value={paymentMode}
                        onChange={(e) =>
                          setPaymentMode(
                            e.target.value as
                              | "UPI_INTENT"
                              | "UPI_COLLECT"
                              | "LEGACY_SANDBOX"
                          )
                        }
                        className="w-full rounded-md border bg-background px-2.5 py-1.5"
                      >
                        <option value="UPI_INTENT">
                          UPI Intent (App Deep-Link + Webhook Verification)
                        </option>
                        <option value="UPI_COLLECT">
                          UPI Collect (VPA Request + Expiry Tracking)
                        </option>
                        <option value="LEGACY_SANDBOX">
                          Direct Sandbox Confirm (Step 5 Flow)
                        </option>
                      </select>
                    </div>

                    {paymentMode === "UPI_INTENT" && (
                      <div className="space-y-1">
                        <label className="font-medium text-muted-foreground">
                          Preferred UPI App
                        </label>
                        <select
                          aria-label="Preferred UPI App"
                          value={selectedUpiApp}
                          onChange={(e) =>
                            setSelectedUpiApp(e.target.value as UpiAppChoice)
                          }
                          className="w-full rounded-md border bg-background px-2.5 py-1.5"
                        >
                          <option value="GPAY">Google Pay (GPay)</option>
                          <option value="PHONEPE">PhonePe</option>
                          <option value="PAYTM">Paytm</option>
                          <option value="BHIM">BHIM UPI</option>
                          <option value="ANY">Any Installed UPI App</option>
                        </select>
                      </div>
                    )}

                    {paymentMode === "UPI_COLLECT" && (
                      <div className="space-y-1">
                        <label className="font-medium text-muted-foreground">
                          UPI ID / VPA (Masked at rest; PIN never collected)
                        </label>
                        <input
                          type="text"
                          value={collectVpa}
                          onChange={(e) => setCollectVpa(e.target.value)}
                          placeholder="name@okhdfcbank"
                          className="w-full rounded-md border bg-background px-2.5 py-1.5"
                        />
                      </div>
                    )}

                    {paymentMode === "LEGACY_SANDBOX" && (
                      <>
                        <div className="space-y-1">
                          <label className="font-medium text-muted-foreground">
                            Sandbox Payment Simulation
                          </label>
                          <select
                            aria-label="Simulated sandbox payment outcome"
                            value={simulatedOutcome}
                            onChange={(e) =>
                              setSimulatedOutcome(
                                e.target.value as
                                  | "SUCCESS"
                                  | "PENDING"
                                  | "FAILED"
                              )
                            }
                            className="w-full rounded-md border bg-background px-2.5 py-1.5"
                          >
                            <option value="SUCCESS">
                              Sandbox: Instant Captured Success
                            </option>
                            <option value="PENDING">
                              Sandbox: Pending (Trigger Webhook Manually)
                            </option>
                            <option value="FAILED">
                              Sandbox: Simulated Decline / Failure
                            </option>
                          </select>
                        </div>

                        <div className="space-y-1">
                          <label className="font-medium text-muted-foreground">
                            Masked UPI VPA Hint (No PIN ever requested)
                          </label>
                          <input
                            type="text"
                            value={maskedVpa}
                            onChange={(e) => setMaskedVpa(e.target.value)}
                            className="w-full rounded-md border bg-background px-2.5 py-1.5"
                          />
                        </div>
                      </>
                    )}

                    {autoPayInfo && (
                      <div className="rounded border border-amber-300/60 bg-amber-50/70 p-2 text-[11px] text-amber-950">
                        <p className="font-semibold">
                          UPI AutoPay &amp; RuPay CC on UPI: Disabled
                        </p>
                        <p>{autoPayInfo.disabled_reason}</p>
                      </div>
                    )}

                    <label className="flex items-start gap-2 pt-1">
                      <input
                        type="checkbox"
                        checked={explicitChecked}
                        onChange={(e) => setExplicitChecked(e.target.checked)}
                        className="mt-0.5 rounded border"
                      />
                      <span>
                        I explicitly confirm this locked INR ₹
                        {session.total_amount} checkout snapshot and authorize a
                        local sandbox payment attempt.
                      </span>
                    </label>

                    <div className="flex gap-2">
                      <Button
                        type="button"
                        className="flex-1"
                        disabled={!explicitChecked || isMutating}
                        onClick={() => void handleConfirmOrder()}
                      >
                        {isMutating ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <CreditCard className="h-4 w-4" />
                        )}
                        Confirm Order
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        disabled={isMutating}
                        onClick={() => void handleCancelCheckout()}
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                )}

                {/* Step 3: Native UPI Intent / Collect Verification & Webhook Controls */}
                {upiPayment && (
                  <div className="space-y-2 rounded-lg border border-indigo-400/40 bg-indigo-50/50 p-3 text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-indigo-950">
                        {upiPayment.upi_flow} ({upiPayment.provider})
                      </span>
                      <Badge variant="outline">
                        {upiReceipt?.status ?? upiPayment.status}
                      </Badge>
                    </div>
                    <p className="font-mono text-[10px] text-muted-foreground">
                      Ref: {upiPayment.payment_reference}
                      {upiPayment.upi_vpa_masked
                        ? ` · VPA ${upiPayment.upi_vpa_masked}`
                        : ""}
                    </p>
                    {upiPayment.intent_uri && (
                      <p className="break-all rounded bg-background/80 p-1.5 font-mono text-[10px]">
                        {upiPayment.intent_uri}
                      </p>
                    )}
                    <p className="text-muted-foreground">
                      {upiPayment.client_redirect_warning}
                    </p>

                    {(upiReceipt?.status ?? upiPayment.status) === "PENDING" && (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={isMutating}
                          onClick={() => void handleVerifyUpiReturn()}
                        >
                          Verify Client Return (Server Poll)
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          disabled={isMutating}
                          onClick={() =>
                            void handleUpiSandboxWebhook("payment.captured")
                          }
                        >
                          Verify Capture Webhook
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={isMutating}
                          onClick={() =>
                            void handleUpiSandboxWebhook("payment.failed")
                          }
                        >
                          Simulate Failure
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={isMutating}
                          onClick={() =>
                            void handleUpiSandboxWebhook("payment.expired")
                          }
                        >
                          Simulate Expiry
                        </Button>
                      </div>
                    )}

                    {(upiReceipt?.status ?? upiPayment.status) === "CAPTURED" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="w-full"
                        disabled={isMutating}
                        onClick={() =>
                          void handleUpiSandboxWebhook("payment.captured", true)
                        }
                      >
                        Replay Authenticated Webhook (Zero Duplicate Orders)
                      </Button>
                    )}

                    {upiReturnCheck && (
                      <p className="rounded bg-background p-1.5 text-muted-foreground">
                        Return Check: client_redirect_trusted=
                        {String(upiReturnCheck.client_redirect_trusted)} ·
                        verified={upiReturnCheck.verified_provider_status}
                      </p>
                    )}

                    {upiWebhookRes && (
                      <p className="rounded bg-background p-1.5 text-muted-foreground">
                        Webhook {upiWebhookRes.event_type} (
                        {upiWebhookRes.processing_status}, sig_verified=
                        {String(upiWebhookRes.signature_verified)}):{" "}
                        {upiWebhookRes.message}
                      </p>
                    )}

                    {upiReceipt && upiReceipt.ledger_events.length > 0 && (
                      <div className="space-y-1 border-t pt-2">
                        <p className="font-semibold text-indigo-950">
                          Immutable Payment Ledger ({upiReceipt.ledger_events.length})
                        </p>
                        {upiReceipt.ledger_events.map((ev) => (
                          <div
                            key={ev.id}
                            className="flex items-center justify-between font-mono text-[10px]"
                          >
                            <span>{ev.event_type}</span>
                            <span>
                              {ev.to_status} · ₹{ev.amount}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {providersInfo && (
                  <div className="rounded-lg border bg-slate-50 p-2.5 text-[11px] space-y-1">
                    <p className="font-semibold">
                      Configured Payment Providers (Sandbox Only)
                    </p>
                    {providersInfo.providers.map((p) => (
                      <div
                        key={p.provider_id}
                        className="flex items-center justify-between gap-2"
                      >
                        <span>{p.display_name}</span>
                        <Badge
                          variant={
                            p.credentials_configured ? "secondary" : "outline"
                          }
                          className="text-[10px]"
                        >
                          {p.health_status}
                        </Badge>
                      </div>
                    ))}
                  </div>
                )}

                {/* Step 3 (Legacy): Pending Sandbox Payment Webhook Simulator */}
                {!upiPayment &&
                  session &&
                  session.status === "PAYMENT_PENDING" &&
                  session.payment_reference && (
                    <div className="space-y-2 rounded-lg border border-blue-500/30 bg-blue-50/50 p-3">
                      <p className="font-semibold text-blue-900">
                        Sandbox Payment Pending ({session.payment_reference})
                      </p>
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          disabled={isMutating}
                          onClick={() =>
                            void handleSimulateWebhook("payment.captured")
                          }
                        >
                          Simulate Payment Success Webhook
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={isMutating}
                          onClick={() =>
                            void handleSimulateWebhook("payment.failed")
                          }
                        >
                          Simulate Failure
                        </Button>
                      </div>
                    </div>
                  )}

                {/* Replay Webhook Idempotency Tester after Paid */}
                {session?.status === "PAID" && session.payment_reference && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="w-full"
                    disabled={isMutating}
                    onClick={() =>
                      void handleSimulateWebhook("payment.captured", true)
                    }
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Replay Payment Webhook (Verify Zero Duplicate Orders)
                  </Button>
                )}

                {webhookLog && (
                  <div className="rounded border bg-muted/40 p-2 text-[11px]">
                    <p className="font-semibold">
                      Webhook {webhookLog.event_type} (
                      {webhookLog.processing_status})
                    </p>
                    <p className="text-muted-foreground">
                      {webhookLog.message}
                    </p>
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
