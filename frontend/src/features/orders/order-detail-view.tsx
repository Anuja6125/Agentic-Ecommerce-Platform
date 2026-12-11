"use client";

import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Loader2,
  PackageCheck,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Truck,
  Wallet,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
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
  approveRefundRequest,
  approveReturnRequest,
  cancelOrderRequest,
  createGrievanceIssue,
  createReturnOrExchange,
  escalateGrievanceIssue,
  fetchCancelEligibility,
  fetchGrievances,
  fetchOrderDetail,
  fetchOrderRefunds,
  fetchOrderReturns,
  fetchOrderTracking,
  fetchReturnEligibility,
  initiateRefundRequest,
  resolveGrievanceIssue,
  simulateReturnPickupEvent,
  simulateTrackingEvent,
} from "@/features/orders/api";
import { ApiError } from "@/lib/api-client";
import type {
  CancellationEligibilityResponse,
  GrievanceRecord,
  OrderDetailResponse,
  OrderTrackingResponse,
  RefundRecord,
  ReturnEligibilityResponse,
  ReturnRecord,
} from "@/types/api";

interface OrderDetailViewProps {
  orderId: string;
}

const RETURN_REASONS = [
  "DAMAGED",
  "DEFECTIVE",
  "WRONG_ITEM",
  "SIZE_ISSUE",
  "NOT_AS_DESCRIBED",
  "OTHER",
] as const;

const IGM_CATEGORIES = [
  "DELAYED_DELIVERY",
  "DAMAGED_PRODUCT",
  "MISSING_ITEM",
  "INCORRECT_PRODUCT",
  "REFUND_DELAY",
  "SELLER_DISPUTE",
  "OTHER",
] as const;

function extractErrorMsg(err: unknown): string {
  if (err instanceof ApiError) {
    const payload = err.payload as { message?: string } | null;
    return payload?.message ?? err.message;
  }
  return err instanceof Error ? err.message : "Operation failed.";
}

export function OrderDetailView({ orderId }: OrderDetailViewProps) {
  const searchParams = useSearchParams();
  const queryUserId = searchParams.get("user_id") ?? undefined;

  const [order, setOrder] = useState<OrderDetailResponse | null>(null);
  const [tracking, setTracking] = useState<OrderTrackingResponse | null>(null);
  const [cancelElig, setCancelElig] =
    useState<CancellationEligibilityResponse | null>(null);
  const [returnElig, setReturnElig] =
    useState<ReturnEligibilityResponse | null>(null);
  const [returns, setReturns] = useState<ReturnRecord[]>([]);
  const [refunds, setRefunds] = useState<RefundRecord[]>([]);
  const [grievances, setGrievances] = useState<GrievanceRecord[]>([]);

  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  // Cancel form state
  const [cancelReason, setCancelReason] = useState("Changed my mind before dispatch");
  const [cancelConfirmChecked, setCancelConfirmChecked] = useState(false);

  // Return / Exchange form state
  const [returnType, setReturnType] = useState<"RETURN" | "EXCHANGE">("RETURN");
  const [returnReasonCode, setReturnReasonCode] = useState<string>("DAMAGED");
  const [returnReasonDetails, setReturnReasonDetails] = useState("");
  const [returnItemId, setReturnItemId] = useState<string>("");
  const [replacementVariantId, setReplacementVariantId] = useState("");

  // Refund form state
  const [refundAmount, setRefundAmount] = useState("");
  const [refundReason, setRefundReason] = useState("Refund requested after cancellation/return");

  // IGM form state
  const [igmCategory, setIgmCategory] = useState<string>("DAMAGED_PRODUCT");
  const [igmDesc, setIgmDesc] = useState("");

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const ord = await fetchOrderDetail(orderId, queryUserId);
      setOrder(ord);
      const uid = queryUserId ?? ord.user_id;
      const [trk, cElig, rElig, retList, refList, igmList] = await Promise.all([
        fetchOrderTracking(orderId, uid),
        fetchCancelEligibility(orderId, uid),
        fetchReturnEligibility(orderId, uid),
        fetchOrderReturns(orderId, uid),
        fetchOrderRefunds(orderId, uid),
        fetchGrievances({ userId: uid, orderId }),
      ]);
      setTracking(trk);
      setCancelElig(cElig);
      setReturnElig(rElig);
      setReturns(retList.returns);
      setRefunds(refList);
      setGrievances(igmList.issues);
      const firstItem = ord.items[0];
      if (firstItem && !returnItemId) {
        setReturnItemId(firstItem.id);
      }
    } catch (err) {
      setBanner({ kind: "error", text: extractErrorMsg(err) });
    } finally {
      setLoading(false);
    }
  }, [orderId, queryUserId, returnItemId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runAction = async (
    key: string,
    fn: () => Promise<string>
  ): Promise<void> => {
    setBusyAction(key);
    setBanner(null);
    try {
      const msg = await fn();
      setBanner({ kind: "success", text: msg });
      await loadAll();
    } catch (err) {
      setBanner({ kind: "error", text: extractErrorMsg(err) });
    } finally {
      setBusyAction(null);
    }
  };

  if (loading && !order) {
    return (
      <main className="mx-auto flex max-w-5xl items-center justify-center py-20 text-sm text-muted-foreground">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        Loading order lifecycle...
      </main>
    );
  }

  if (!order) {
    return (
      <main className="mx-auto max-w-5xl px-4 py-8">
        <p className="text-sm text-destructive">
          {banner?.text ?? "Order not found."}
        </p>
        <Link href="/orders" className="mt-4 inline-block text-sm underline">
          Back to Orders
        </Link>
      </main>
    );
  }

  const activeUserId = queryUserId ?? order.user_id;

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link
            href="/orders"
            className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Orders &amp; Resolution
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-3">
            <h1 className="font-mono text-2xl font-bold">{order.order_number}</h1>
            <Badge>{order.status}</Badge>
            {order.order_number.startsWith("ORD-ONDC-") && (
              <Badge variant="outline" className="border-amber-400 bg-amber-50 text-amber-900">
                ONDC Beckn Network (Simulated Seller)
              </Badge>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            Total ₹{order.total_amount} (Subtotal ₹{order.subtotal_amount} • GST ₹
            {order.gst_amount} • Delivery ₹{order.delivery_charge})
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void loadAll()}
          disabled={loading}
        >
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          Refresh State
        </Button>
      </div>

      {banner && (
        <div
          className={`flex items-center gap-2 rounded-lg border px-4 py-3 text-sm ${
            banner.kind === "success"
              ? "border-emerald-300 bg-emerald-50 text-emerald-900"
              : "border-destructive/40 bg-destructive/10 text-destructive"
          }`}
        >
          {banner.kind === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      {/* Multi-Merchant Shipments & Local Tracking Simulator */}
      {tracking && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center justify-between text-base">
              <span className="flex items-center gap-2">
                <Truck className="h-4 w-4" />
                Multi-Merchant Shipments &amp; Tracking Timeline
              </span>
              <Badge variant="secondary">Simulated Local Tracking</Badge>
            </CardTitle>
            <CardDescription>{tracking.disclaimer}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-3 md:grid-cols-2">
              {tracking.shipments.map((s) => (
                <div key={s.id} className="rounded-lg border p-3 text-xs space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">
                      {s.merchant_name ?? "Merchant Shipment"}
                    </span>
                    <Badge variant="outline">{s.status}</Badge>
                  </div>
                  <p className="font-mono text-[11px] text-muted-foreground">
                    {s.carrier_name} • {s.tracking_number}
                  </p>
                  {s.estimated_delivery_at && (
                    <p className="text-[11px] text-muted-foreground">
                      Estimated Delivery:{" "}
                      {new Date(s.estimated_delivery_at).toLocaleDateString("en-IN")}
                    </p>
                  )}
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {(
                      [
                        "PROCESSING",
                        "PACKED",
                        "DISPATCHED",
                        "OUT_FOR_DELIVERY",
                        "DELIVERED",
                      ] as const
                    ).map((ev) => (
                      <Button
                        key={ev}
                        variant="outline"
                        size="sm"
                        className="h-6 px-2 text-[10px]"
                        disabled={busyAction !== null}
                        onClick={() =>
                          void runAction(`trk-${s.id}-${ev}`, async () => {
                            await simulateTrackingEvent(order.id, {
                              event_type: ev,
                              shipment_id: s.id,
                            });
                            return `Simulated tracking event ${ev} recorded.`;
                          })
                        }
                      >
                        Sim {ev}
                      </Button>
                    ))}
                  </div>
                </div>
              ))}
            </div>

            <div className="space-y-2">
              <p className="text-xs font-semibold">
                Append-Only Event Timeline ({tracking.timeline.length})
              </p>
              <div className="space-y-1.5 border-l-2 border-primary/30 pl-3">
                {tracking.timeline.map((ev) => (
                  <div key={ev.id} className="text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold">{ev.event_type}</span>
                      <span className="text-[11px] text-muted-foreground">
                        {new Date(ev.occurred_at).toLocaleString("en-IN")}
                      </span>
                      {ev.simulated && (
                        <Badge variant="secondary" className="text-[10px]">
                          Simulated
                        </Badge>
                      )}
                    </div>
                    <p className="text-muted-foreground">
                      {ev.description}
                      {ev.location ? ` — ${ev.location}` : ""}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Items + Cancellation & Return/Exchange */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <XCircle className="h-4 w-4" />
              Order Cancellation
            </CardTitle>
            <CardDescription>
              {cancelElig?.reason ?? "Checking deterministic cancellation policy..."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {order.items.map((item) => (
              <div
                key={item.id}
                className="flex items-center justify-between rounded border p-2.5"
              >
                <div>
                  <p className="font-medium">{item.product_name_snapshot}</p>
                  <p className="text-[11px] text-muted-foreground">
                    SKU {item.sku_snapshot} • Qty {item.quantity} • ₹
                    {item.line_total}
                  </p>
                </div>
                <Badge variant="outline">{item.item_status}</Badge>
              </div>
            ))}

            {cancelElig?.eligible && (
              <div className="space-y-2.5 rounded-md border bg-muted/20 p-3">
                <p className="font-medium">
                  Eligible Refundable Estimate: ₹{cancelElig.cancellable_amount}
                </p>
                <input
                  type="text"
                  value={cancelReason}
                  onChange={(e) => setCancelReason(e.target.value)}
                  placeholder="Reason for cancellation"
                  className="w-full rounded-md border bg-background px-2.5 py-1.5 text-xs"
                />
                <label className="flex items-start gap-2 text-[11px]">
                  <input
                    type="checkbox"
                    checked={cancelConfirmChecked}
                    onChange={(e) => setCancelConfirmChecked(e.target.checked)}
                    className="mt-0.5"
                  />
                  <span>
                    I explicitly confirm cancelling this order. I understand
                    cancellation releases inventory and refunds are settled
                    separately via the deterministic Refund Engine.
                  </span>
                </label>
                <Button
                  variant="outline"
                  size="sm"
                  className="border-destructive text-destructive hover:bg-destructive/10"
                  disabled={
                    !cancelConfirmChecked ||
                    cancelReason.trim().length < 3 ||
                    busyAction !== null
                  }
                  onClick={() =>
                    void runAction("cancel-order", async () => {
                      const res = await cancelOrderRequest(order.id, {
                        user_id: activeUserId,
                        reason: cancelReason,
                        idempotency_key: `ui-cancel-${order.id}`,
                      });
                      return `${res.cancellation_scope} cancellation confirmed (${res.cancellation_reference}). ${res.refund_note}`;
                    })
                  }
                >
                  Confirm Full Order Cancellation
                </Button>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <RotateCcw className="h-4 w-4" />
              Returns &amp; Exchanges
            </CardTitle>
            <CardDescription>
              {returnElig?.reason ?? "Checking return window & product policy..."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {returnElig?.eligible && (
              <div className="space-y-2.5 rounded-md border bg-muted/20 p-3">
                <div className="flex gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant={returnType === "RETURN" ? "default" : "outline"}
                    onClick={() => setReturnType("RETURN")}
                  >
                    Return for Refund
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={returnType === "EXCHANGE" ? "default" : "outline"}
                    onClick={() => setReturnType("EXCHANGE")}
                  >
                    Exchange Variant
                  </Button>
                </div>

                <select
                  value={returnItemId}
                  onChange={(e) => setReturnItemId(e.target.value)}
                  className="w-full rounded-md border bg-background px-2 py-1.5 text-xs"
                >
                  {returnElig.items
                    .filter((i) => i.eligible)
                    .map((i) => (
                      <option key={i.order_item_id} value={i.order_item_id}>
                        {i.product_name} ({i.sku}) — {i.quantity} unit(s)
                      </option>
                    ))}
                </select>

                <select
                  value={returnReasonCode}
                  onChange={(e) => setReturnReasonCode(e.target.value)}
                  className="w-full rounded-md border bg-background px-2 py-1.5 text-xs"
                >
                  {RETURN_REASONS.map((rc) => (
                    <option key={rc} value={rc}>
                      {rc}
                    </option>
                  ))}
                </select>

                {returnType === "EXCHANGE" && (
                  <input
                    type="text"
                    value={replacementVariantId}
                    onChange={(e) => setReplacementVariantId(e.target.value)}
                    placeholder="Replacement Product Variant UUID (stock verified)"
                    className="w-full rounded-md border bg-background px-2.5 py-1.5 text-xs font-mono"
                  />
                )}

                <input
                  type="text"
                  value={returnReasonDetails}
                  onChange={(e) => setReturnReasonDetails(e.target.value)}
                  placeholder="Describe the issue (optional)"
                  className="w-full rounded-md border bg-background px-2.5 py-1.5 text-xs"
                />

                <Button
                  size="sm"
                  disabled={busyAction !== null}
                  onClick={() =>
                    void runAction("create-return", async () => {
                      const created = await createReturnOrExchange(order.id, {
                        user_id: activeUserId,
                        order_item_id: returnItemId || undefined,
                        return_type: returnType,
                        reason_code: returnReasonCode,
                        reason_details: returnReasonDetails || undefined,
                        replacement_variant_id:
                          returnType === "EXCHANGE" && replacementVariantId
                            ? replacementVariantId.trim()
                            : undefined,
                      });
                      return `${created.return_type} ${created.return_number} submitted (Status: ${created.status}).`;
                    })
                  }
                >
                  Submit {returnType} Request
                </Button>
              </div>
            )}

            {returns.length > 0 && (
              <div className="space-y-2">
                {returns.map((ret) => (
                  <div key={ret.id} className="rounded border p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold">
                        {ret.return_number} ({ret.return_type})
                      </span>
                      <Badge variant="outline">{ret.status}</Badge>
                    </div>
                    <p className="text-muted-foreground">
                      Reason: {ret.reason_code} • Qty {ret.quantity}
                      {ret.refund_amount ? ` • Refund ₹${ret.refund_amount}` : ""}
                    </p>
                    {ret.pickup_tracking_number && (
                      <p className="font-mono text-[11px] text-muted-foreground">
                        Pickup AWB (Simulated): {ret.pickup_tracking_number}
                      </p>
                    )}
                    {ret.replacement_note && (
                      <p className="text-[11px] text-amber-700">
                        {ret.replacement_note}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {ret.status === "REQUESTED" && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 px-2 text-[10px]"
                          disabled={busyAction !== null}
                          onClick={() =>
                            void runAction(`approve-ret-${ret.id}`, async () => {
                              await approveReturnRequest(ret.id);
                              return `Return ${ret.return_number} approved & simulated pickup scheduled.`;
                            })
                          }
                        >
                          Approve &amp; Schedule Pickup
                        </Button>
                      )}
                      {ret.status === "PICKUP_SCHEDULED" && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 px-2 text-[10px]"
                          disabled={busyAction !== null}
                          onClick={() =>
                            void runAction(`in-transit-${ret.id}`, async () => {
                              await simulateReturnPickupEvent(
                                ret.id,
                                "RETURN_IN_TRANSIT"
                              );
                              return `Return ${ret.return_number} marked in transit (simulated).`;
                            })
                          }
                        >
                          Sim In Transit
                        </Button>
                      )}
                      {ret.status === "PICKED_UP" && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 px-2 text-[10px]"
                          disabled={busyAction !== null}
                          onClick={() =>
                            void runAction(`received-${ret.id}`, async () => {
                              await simulateReturnPickupEvent(
                                ret.id,
                                "RETURN_RECEIVED"
                              );
                              return `Return ${ret.return_number} received at warehouse (simulated).`;
                            })
                          }
                        >
                          <PackageCheck className="mr-1 h-3 w-3" />
                          Sim Received
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Deterministic Refund Engine + ONDC IGM Grievances */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center justify-between text-base">
              <span className="flex items-center gap-2">
                <Wallet className="h-4 w-4" />
                Deterministic Refund Engine
              </span>
              <Badge variant="secondary">Sandbox Settlement</Badge>
            </CardTitle>
            <CardDescription>
              INR Decimal ceiling enforced. Auto-approved up to ₹5,000; refunds
              above ₹5,000 or flagged for repeat abuse require human approval.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="space-y-2 rounded-md border bg-muted/20 p-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <input
                  type="text"
                  value={refundAmount}
                  onChange={(e) => setRefundAmount(e.target.value)}
                  placeholder="Amount INR (blank = remaining)"
                  className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
                />
                <input
                  type="text"
                  value={refundReason}
                  onChange={(e) => setRefundReason(e.target.value)}
                  placeholder="Refund reason"
                  className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
                />
              </div>
              <Button
                size="sm"
                disabled={busyAction !== null || refundReason.trim().length < 3}
                onClick={() =>
                  void runAction("init-refund", async () => {
                    const amt = refundAmount.trim();
                    if (amt && (Number.isNaN(Number(amt)) || Number(amt) <= 0)) {
                      throw new Error(
                        "Refund amount must be a positive INR number."
                      );
                    }
                    const rf = await initiateRefundRequest(order.id, {
                      user_id: activeUserId,
                      amount: amt || undefined,
                      reason: refundReason.trim(),
                      auto_dispatch_sandbox: true,
                      simulate_outcome: "SUCCEEDED",
                    });
                    return rf.requires_human_approval
                      ? `Refund ₹${rf.amount} queued for HUMAN APPROVAL (${rf.escalation_reason}).`
                      : `Sandbox refund ₹${rf.amount} processed (Status: ${rf.status}).`;
                  })
                }
              >
                Initiate Sandbox Refund
              </Button>
            </div>

            {refunds.length === 0 ? (
              <p className="text-muted-foreground">No refunds recorded yet.</p>
            ) : (
              refunds.map((rf) => (
                <div key={rf.id} className="rounded border p-2.5 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">
                      ₹{rf.amount} {rf.currency}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline">{rf.status}</Badge>
                      <Badge
                        variant={
                          rf.approval_status === "PENDING_HUMAN_APPROVAL"
                            ? "destructive"
                            : "secondary"
                        }
                      >
                        {rf.approval_status}
                      </Badge>
                    </div>
                  </div>
                  {rf.escalation_reason && (
                    <p className="text-amber-700">{rf.escalation_reason}</p>
                  )}
                  {rf.provider_refund_id && (
                    <p className="font-mono text-[11px] text-muted-foreground">
                      Sandbox Ref: {rf.provider_refund_id}
                    </p>
                  )}
                  {rf.approval_status === "PENDING_HUMAN_APPROVAL" && (
                    <Button
                      size="sm"
                      variant="default"
                      className="h-7 text-xs"
                      disabled={busyAction !== null}
                      onClick={() =>
                        void runAction(`approve-rf-${rf.id}`, async () => {
                          const approved = await approveRefundRequest(rf.id, {
                            approver_id: "ops-finance-lead",
                            approved: true,
                            notes: "Verified high-value refund in Orders UI",
                            auto_dispatch_sandbox: true,
                          });
                          return `Refund ₹${approved.amount} approved & settled (${approved.status}).`;
                        })
                      }
                    >
                      Human Ops: Approve &amp; Settle Sandbox Refund
                    </Button>
                  )}
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center justify-between text-base">
              <span className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4" />
                ONDC IGM Grievance Desk
              </span>
              <Badge variant="secondary">Simulated IGM</Badge>
            </CardTitle>
            <CardDescription>
              Local ONDC IGM-compatible grievance workflow with SLA deadlines
              and escalation (not live ONDC).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="space-y-2 rounded-md border bg-muted/20 p-3">
              <select
                value={igmCategory}
                onChange={(e) => setIgmCategory(e.target.value)}
                className="w-full rounded-md border bg-background px-2 py-1.5 text-xs"
              >
                {IGM_CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <textarea
                rows={2}
                value={igmDesc}
                onChange={(e) => setIgmDesc(e.target.value)}
                placeholder="Describe the delivery, product, or seller grievance..."
                className="w-full rounded-md border bg-background px-2.5 py-1.5 text-xs"
              />
              <Button
                size="sm"
                disabled={igmDesc.trim().length < 5 || busyAction !== null}
                onClick={() =>
                  void runAction("create-igm", async () => {
                    const g = await createGrievanceIssue({
                      user_id: activeUserId,
                      order_id: order.id,
                      category: igmCategory,
                      description: igmDesc.trim(),
                    });
                    setIgmDesc("");
                    return `Opened simulated IGM issue ${g.issue_number} (${g.external_igm_id}).`;
                  })
                }
              >
                Open IGM Grievance
              </Button>
            </div>

            {grievances.map((g) => (
              <div key={g.id} className="rounded border p-2.5 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-mono font-semibold">
                    {g.issue_number} ({g.category})
                  </span>
                  <Badge>{g.status}</Badge>
                </div>
                <p className="text-muted-foreground">{g.description}</p>
                <p className="text-[11px] text-muted-foreground">
                  Response Due:{" "}
                  {new Date(g.response_due_at).toLocaleString("en-IN")} •
                  Resolution Due:{" "}
                  {new Date(g.resolution_due_at).toLocaleString("en-IN")}
                </p>
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {g.status !== "ESCALATED" && g.status !== "CLOSED" && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-6 border-destructive px-2 text-[10px] text-destructive hover:bg-destructive/10"
                      disabled={busyAction !== null}
                      onClick={() =>
                        void runAction(`esc-${g.id}`, async () => {
                          await escalateGrievanceIssue(g.id, {
                            user_id: activeUserId,
                            reason: "Customer requested GRO/ODR escalation",
                          });
                          return `Grievance ${g.issue_number} escalated (simulated IGM).`;
                        })
                      }
                    >
                      Escalate to GRO
                    </Button>
                  )}
                  {g.status !== "RESOLVED" && g.status !== "CLOSED" && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-6 px-2 text-[10px]"
                      disabled={busyAction !== null}
                      onClick={() =>
                        void runAction(`res-${g.id}`, async () => {
                          await resolveGrievanceIssue(
                            g.id,
                            "Resolved after deterministic investigation."
                          );
                          return `Grievance ${g.issue_number} marked RESOLVED.`;
                        })
                      }
                    >
                      Mark Resolved
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
