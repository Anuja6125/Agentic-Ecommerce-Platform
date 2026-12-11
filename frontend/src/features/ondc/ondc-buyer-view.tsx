"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Network,
  RefreshCw,
  Search,
  ShieldCheck,
  ShoppingBag,
  XCircle,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  executeOndcCancel,
  executeOndcConfirm,
  executeOndcInit,
  executeOndcSearch,
  executeOndcSelect,
  executeOndcStatus,
  fetchOndcHealth,
  fetchOndcTransactionDetail,
  fetchOndcTransactions,
} from "@/features/ondc/api";
import { apiFetch } from "@/lib/api-client";
import type {
  OndcConfirmResponse,
  OndcInitResponse,
  OndcNetworkHealthResponse,
  OndcNormalizedOffer,
  OndcSearchResponse,
  OndcSelectResponse,
  OndcTransactionDetailResponse,
  OndcTransactionSummaryRead,
} from "@/types/api";

interface DemoUser {
  id: string;
  full_name: string;
  email: string;
}

function getErrText(err: unknown): string {
  if (err instanceof Error) return err.message;
  return "Unexpected ONDC connector error.";
}

export function OndcBuyerView() {
  const [userId, setUserId] = useState<string>("");
  const [userLabel, setUserLabel] = useState<string>("Loading shopper...");
  const [health, setHealth] = useState<OndcNetworkHealthResponse | null>(null);
  const [transactions, setTransactions] = useState<OndcTransactionSummaryRead[]>([]);
  const [query, setQuery] = useState<string>("all");
  const [city, setCity] = useState<string>("std:080");
  const [searchRes, setSearchRes] = useState<OndcSearchResponse | null>(null);
  const [selectedOffers, setSelectedOffers] = useState<Record<string, OndcNormalizedOffer>>({});
  const [selectRes, setSelectRes] = useState<OndcSelectResponse | null>(null);
  const [initRes, setInitRes] = useState<OndcInitResponse | null>(null);
  const [confirmRes, setConfirmRes] = useState<OndcConfirmResponse | null>(null);
  const [txDetail, setTxDetail] = useState<OndcTransactionDetailResponse | null>(null);
  const [explicitConfirmChecked, setExplicitConfirmChecked] = useState<boolean>(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  const loadBootstrap = useCallback(async () => {
    try {
      const [h, users] = await Promise.all([
        fetchOndcHealth(),
        apiFetch<DemoUser[]>("/api/v1/users?limit=5").catch(() => []),
      ]);
      setHealth(h);
      const firstUser = users[0];
      if (firstUser && !userId) {
        setUserId(firstUser.id);
        setUserLabel(`${firstUser.full_name} (${firstUser.email})`);
        const txs = await fetchOndcTransactions(firstUser.id);
        setTransactions(txs);
      } else if (userId) {
        const txs = await fetchOndcTransactions(userId);
        setTransactions(txs);
      }
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    }
  }, [userId]);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  const refreshDetail = async (txId: string) => {
    if (!txId || !userId) return;
    const detail = await fetchOndcTransactionDetail(txId, userId);
    setTxDetail(detail);
    const txs = await fetchOndcTransactions(userId);
    setTransactions(txs);
  };

  const handleSearch = async () => {
    if (!userId) return;
    setBusy("search");
    setBanner(null);
    setSelectRes(null);
    setInitRes(null);
    setConfirmRes(null);
    setExplicitConfirmChecked(false);
    setSelectedOffers({});
    try {
      const res = await executeOndcSearch({ user_id: userId, query: query.trim() || "all", city });
      setSearchRes(res);
      await refreshDetail(res.transaction_id);
      setBanner({
        kind: "success",
        text: `ONDC search completed: ${res.offers.length} normalized offers from ${res.sellers_responded}/${res.sellers_queried} simulated sellers.`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  const toggleOffer = (offer: OndcNormalizedOffer) => {
    const key = `${offer.bpp_id}::${offer.item_id}`;
    setSelectedOffers((prev) => {
      const next = { ...prev };
      if (next[key]) {
        delete next[key];
      } else {
        next[key] = offer;
      }
      return next;
    });
  };

  const handleSelect = async () => {
    if (!searchRes || !userId) return;
    const chosen = Object.values(selectedOffers);
    if (chosen.length === 0) return;
    setBusy("select");
    setBanner(null);
    try {
      const res = await executeOndcSelect({
        user_id: userId,
        transaction_id: searchRes.transaction_id,
        items: chosen.map((o) => ({
          bpp_id: o.bpp_id,
          provider_id: o.provider_id,
          item_id: o.item_id,
          fulfillment_id: o.fulfillment_id,
          quantity: 1,
        })),
      });
      setSelectRes(res);
      await refreshDetail(searchRes.transaction_id);
      setBanner({
        kind: "success",
        text: `Quotes revalidated across ${res.seller_quotes.length} ONDC seller(s). Grand total: ₹${res.grand_total_inr}.`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  const handleInit = async () => {
    if (!searchRes || !userId) return;
    setBusy("init");
    setBanner(null);
    try {
      const res = await executeOndcInit({
        user_id: userId,
        transaction_id: searchRes.transaction_id,
        payment_method: "UPI",
      });
      setInitRes(res);
      await refreshDetail(searchRes.transaction_id);
      setBanner({
        kind: "success",
        text: `ONDC init complete (₹${res.grand_total_inr}). Explicit user confirmation is required before order confirmation.`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  const handleConfirm = async () => {
    if (!searchRes || !userId) return;
    setBusy("confirm");
    setBanner(null);
    try {
      const res = await executeOndcConfirm({
        user_id: userId,
        transaction_id: searchRes.transaction_id,
        idempotency_key: `ui-confirm-${searchRes.transaction_id}-${Date.now()}`,
        explicit_user_confirmation: explicitConfirmChecked,
        confirmation_actor: "USER",
        payment_method: "UPI",
      });
      setConfirmRes(res);
      await refreshDetail(searchRes.transaction_id);
      setBanner({
        kind: "success",
        text: `ONDC order ${res.order_number ?? ""} confirmed with ${res.fulfillment_groups.length} seller fulfillment group(s).`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  const handleSellerStatus = async (bppId: string, nextState: string) => {
    if (!confirmRes || !userId) return;
    setBusy(`status:${bppId}`);
    setBanner(null);
    try {
      const res = await executeOndcStatus({
        user_id: userId,
        transaction_id: confirmRes.transaction_id,
        bpp_id: bppId,
        simulate_next_state: nextState,
      });
      setConfirmRes((prev) =>
        prev
          ? {
              ...prev,
              order_status: res.parent_order_status,
              fulfillment_groups: res.seller_fulfillments,
            }
          : prev
      );
      await refreshDetail(confirmRes.transaction_id);
      setBanner({
        kind: "success",
        text: `ONDC on_status synced (${bppId} → ${nextState}). Parent order: ${res.parent_order_status}.`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  const handleSellerCancel = async (bppId: string) => {
    if (!confirmRes || !userId) return;
    setBusy(`cancel:${bppId}`);
    setBanner(null);
    try {
      const res = await executeOndcCancel({
        user_id: userId,
        transaction_id: confirmRes.transaction_id,
        bpp_id: bppId,
        explicit_user_confirmation: true,
        confirmation_actor: "USER",
        idempotency_key: `ui-cancel-${bppId}-${Date.now()}`,
      });
      setConfirmRes((prev) =>
        prev
          ? {
              ...prev,
              order_status: res.parent_order_status,
              fulfillment_groups: res.seller_fulfillments,
            }
          : prev
      );
      await refreshDetail(confirmRes.transaction_id);
      setBanner({
        kind: "success",
        text: `Cancelled seller fulfillment group ${bppId}. Parent order status aggregated to ${res.parent_order_status}.`,
      });
    } catch (err) {
      setBanner({ kind: "error", text: getErrText(err) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Network className="h-5 w-5 text-primary" />
            <h1 className="text-2xl font-bold tracking-tight">
              ONDC Beckn Buyer App Connector
            </h1>
            <Badge variant="outline" className="border-amber-400 bg-amber-50 text-amber-900">
              {health?.connectivity_status ?? "SIMULATOR_ONLY"}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Beckn v{health?.protocol_version ?? "1.2.0"} • Domain {health?.domain ?? "ONDC:RET10"} •
            Ed25519 + BLAKE-512 Signed Callbacks • Active Shopper: {userLabel}
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void loadBootstrap()}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          Refresh Network Health
        </Button>
      </div>

      {/* Explicit Simulator Disclosure */}
      <div className="flex items-start gap-2.5 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-950">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
        <div>
          <p className="font-semibold">
            Local Deterministic ONDC Beckn Simulator (NOT Live ONDC Network)
          </p>
          <p className="mt-0.5">
            {health?.connectivity_detail ??
              "Simulated ONDC seller nodes operate locally over seeded PostgreSQL merchants with real RFC 8032 Ed25519 + BLAKE-512 callback signing. No requests leave localhost unless valid ONDC sandbox credentials are configured."}
          </p>
        </div>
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
            <XCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      {/* Network Health & Simulated Seller Roster */}
      {health && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center justify-between text-base">
              <span className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-emerald-600" />
                Buyer App Identity &amp; Registered Simulated Sellers
              </span>
              <span className="font-mono text-xs text-muted-foreground">
                BAP: {health.bap_id}
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-3">
            {health.simulated_sellers.map((s) => (
              <div
                key={s.bpp_id}
                className="rounded-md border bg-slate-50 p-3 text-xs space-y-1"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold">{s.display_name}</span>
                  <Badge variant="secondary" className="text-[10px]">
                    Simulated BPP
                  </Badge>
                </div>
                <p className="font-mono text-[11px] text-muted-foreground">{s.bpp_id}</p>
                <p className="text-[11px] text-muted-foreground">
                  Provider: {s.provider_id} • Key: {s.unique_key_id}
                </p>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Step 1: Beckn Search */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 text-base">
            <Search className="h-4 w-4" />
            1. Beckn Search (Multi-Seller Discovery)
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search across ONDC sellers (e.g. shoes, headphones, all)"
              className="flex-1 min-w-[220px] rounded-md border bg-background px-3 py-2 text-sm"
            />
            <input
              type="text"
              value={city}
              onChange={(e) => setCity(e.target.value)}
              placeholder="City STD code (std:080)"
              className="w-32 rounded-md border bg-background px-3 py-2 font-mono text-sm"
            />
            <Button onClick={() => void handleSearch()} disabled={busy === "search" || !userId}>
              {busy === "search" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
              Broadcast Beckn Search
            </Button>
          </div>

          {searchRes && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                <span>
                  Transaction <span className="font-mono font-medium">{searchRes.transaction_id}</span>{" "}
                  • State: <Badge variant="outline">{searchRes.lifecycle_state}</Badge>
                </span>
                <span>{searchRes.disclaimer}</span>
              </div>

              <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                {searchRes.offers.map((offer) => {
                  const key = `${offer.bpp_id}::${offer.item_id}`;
                  const isPicked = Boolean(selectedOffers[key]);
                  return (
                    <div
                      key={key}
                      className={`rounded-lg border p-3 text-xs space-y-2 transition ${
                        isPicked ? "border-primary bg-primary/5" : "bg-background"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="font-semibold text-sm">{offer.title}</p>
                        <Badge variant="outline" className="shrink-0 text-[10px]">
                          {offer.network_label}
                        </Badge>
                      </div>
                      <p className="text-muted-foreground">
                        Seller: <span className="font-medium text-foreground">{offer.provider_name}</span>
                      </p>
                      <p className="font-mono text-[11px] text-muted-foreground">
                        {offer.bpp_id} • {offer.provider_id}
                      </p>
                      <div className="flex items-baseline justify-between">
                        <span className="text-base font-bold">₹{offer.price_inr}</span>
                        <span className="text-muted-foreground">
                          GST {offer.gst_rate_pct}% • Ship ₹{offer.shipping_charge_inr}
                        </span>
                      </div>
                      <p className="text-[11px] text-muted-foreground">
                        Stock: {offer.available_quantity} • {offer.estimated_delivery_label}
                      </p>
                      <Button
                        size="sm"
                        variant={isPicked ? "default" : "outline"}
                        className="w-full"
                        onClick={() => toggleOffer(offer)}
                      >
                        {isPicked ? "Selected for Quote" : "Select Offer"}
                      </Button>
                    </div>
                  );
                })}
              </div>

              <div className="flex justify-end">
                <Button
                  onClick={() => void handleSelect()}
                  disabled={busy === "select" || Object.keys(selectedOffers).length === 0}
                >
                  {busy === "select" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
                  2. Execute Beckn Select ({Object.keys(selectedOffers).length} offer(s))
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Step 2 & 3: Select Quote + Init + Explicit Confirmation Guardrail */}
      {selectRes && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center justify-between text-base">
              <span className="flex items-center gap-2">
                <ShoppingBag className="h-4 w-4" />
                2–4. Deterministic Quote Revalidation, Init &amp; Explicit User Confirmation
              </span>
              <Badge>{selectRes.lifecycle_state}</Badge>
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-3 md:grid-cols-2">
              {selectRes.seller_quotes.map((sq) => (
                <div key={sq.bpp_id} className="rounded-lg border p-3 text-xs space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">{sq.provider_name}</span>
                    <Badge variant={sq.status === "QUOTED" ? "secondary" : "destructive"}>
                      {sq.status}
                    </Badge>
                  </div>
                  <p className="font-mono text-[11px] text-muted-foreground">
                    Quote Ref: {sq.quote_ref}
                  </p>
                  <p>
                    Subtotal ₹{sq.subtotal_inr} • GST ₹{sq.gst_amount_inr} • Delivery ₹
                    {sq.shipping_charge_inr} • <strong>Total ₹{sq.total_inr}</strong>
                  </p>
                  <p className="text-muted-foreground">{sq.estimated_delivery_label}</p>
                </div>
              ))}
            </div>

            {!initRes ? (
              <Button
                onClick={() => void handleInit()}
                disabled={busy === "init" || selectRes.has_blocking_issues}
              >
                {busy === "init" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
                3. Execute Beckn Init (Lock Terms — Total ₹{selectRes.grand_total_inr})
              </Button>
            ) : (
              <div className="space-y-3 rounded-lg border border-primary/30 bg-primary/5 p-4 text-xs">
                <p className="font-semibold text-sm">
                  ONDC Order Initialized — Payable ₹{initRes.grand_total_inr} (Subtotal ₹
                  {initRes.subtotal_inr} + GST ₹{initRes.gst_amount_inr} + Shipping ₹
                  {initRes.shipping_amount_inr})
                </p>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={explicitConfirmChecked}
                    onChange={(e) => setExplicitConfirmChecked(e.target.checked)}
                    className="h-4 w-4"
                  />
                  <span>
                    I explicitly confirm placing this ONDC simulator order and sandbox payment of ₹
                    {initRes.grand_total_inr}.
                  </span>
                </label>
                <Button
                  onClick={() => void handleConfirm()}
                  disabled={busy === "confirm" || !explicitConfirmChecked}
                >
                  {busy === "confirm" && <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />}
                  4. Confirm ONDC Order (Explicit USER Guardrail)
                </Button>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Step 5: Confirmed Multi-Seller Fulfillment Groups */}
      {confirmRes && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
              <span>
                Confirmed Parent Order{" "}
                <span className="font-mono">{confirmRes.order_number}</span>
              </span>
              <div className="flex items-center gap-2">
                <Badge>{confirmRes.order_status}</Badge>
                {confirmRes.order_id && (
                  <Link
                    href={`/orders/${confirmRes.order_id}`}
                    className="text-xs text-primary underline"
                  >
                    Open in Orders &amp; Resolution
                  </Link>
                )}
              </div>
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {confirmRes.fulfillment_groups.map((fg) => (
              <div
                key={fg.fulfillment_group_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-xs"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-semibold">{fg.fulfillment_number}</span>
                    <Badge variant="outline">{fg.status}</Badge>
                    <Badge variant="secondary">ONDC Simulated Seller</Badge>
                  </div>
                  <p className="text-muted-foreground">
                    BPP: <span className="font-mono">{fg.bpp_id}</span> • Payable ₹
                    {fg.payable_amount_inr}
                  </p>
                </div>
                {fg.bpp_id && fg.status !== "CANCELLED" && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy !== null}
                      onClick={() => void handleSellerStatus(fg.bpp_id!, "Order-picked-up")}
                    >
                      Simulate Dispatched
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy !== null}
                      onClick={() => void handleSellerStatus(fg.bpp_id!, "Order-delivered")}
                    >
                      Simulate Delivered
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="border-destructive/50 text-destructive hover:bg-destructive/10"
                      disabled={busy !== null}
                      onClick={() => void handleSellerCancel(fg.bpp_id!)}
                    >
                      Cancel Seller Group
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Protocol Audit Trail & Recent Transactions */}
      {txDetail && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">
              Signed Beckn Protocol Messages ({txDetail.messages.length}) &amp; Dead Letters (
              {txDetail.dead_letters.length})
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {txDetail.messages.map((m) => (
              <div
                key={m.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border px-3 py-2"
              >
                <div className="flex items-center gap-2">
                  <Badge variant="outline">{m.direction}</Badge>
                  <span className="font-mono font-semibold">{m.action}</span>
                  <span className="font-mono text-muted-foreground">{m.bpp_id ?? "gateway"}</span>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={m.ack_status === "ACK" ? "secondary" : "destructive"}>
                    {m.ack_status}
                  </Badge>
                  <Badge variant="outline">
                    {m.signature_verified ? "Ed25519 Verified" : "Unverified"}
                  </Badge>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {transactions.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">
              Recent ONDC Transactions ({transactions.length})
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {transactions.slice(0, 6).map((t) => (
              <div
                key={t.transaction_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border px-3 py-2"
              >
                <span className="font-mono">{t.transaction_id}</span>
                <div className="flex items-center gap-2">
                  <Badge variant="outline">{t.lifecycle_state}</Badge>
                  {t.quoted_total_inr && <span>₹{t.quoted_total_inr}</span>}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void refreshDetail(t.transaction_id)}
                  >
                    Inspect
                  </Button>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </main>
  );
}
