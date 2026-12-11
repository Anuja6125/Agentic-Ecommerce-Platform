"use client";

import {
  Activity,
  AlertTriangle,
  Bell,
  History,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  Trash2,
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
import { fetchDemoUsers } from "@/features/commerce/api";
import { ensureDemoLogin } from "@/lib/auth";
import {
  deleteWatchRule,
  fetchProductPriceHistory,
  fetchWatchdogNotifications,
  fetchWatchdogStatus,
  fetchWatchRuleEvents,
  fetchWatchRules,
  pauseWatchRule,
  resumeWatchRule,
  setWatchdogWhatsappConsent,
  triggerWatchdogPoll,
  updateWatchRule,
} from "@/features/watchlist/api";
import type {
  DemoUserSummary,
  NotificationRecord,
  ProductPriceHistoryResponse,
  WatchdogStatusResponse,
  WatchRuleEventRead,
  WatchRuleRead,
} from "@/types/api";

export function WatchlistView() {
  const [users, setUsers] = useState<DemoUserSummary[]>([]);
  const [selectedUserId, setSelectedUserId] = useState("");
  const [rules, setRules] = useState<WatchRuleRead[]>([]);
  const [statusInfo, setStatusInfo] = useState<WatchdogStatusResponse | null>(
    null
  );
  const [notifications, setNotifications] = useState<NotificationRecord[]>([]);
  const [selectedRule, setSelectedRule] = useState<WatchRuleRead | null>(null);
  const [ruleEvents, setRuleEvents] = useState<WatchRuleEventRead[]>([]);
  const [priceHistory, setPriceHistory] =
    useState<ProductPriceHistoryResponse | null>(null);
  const [editTargetById, setEditTargetById] = useState<Record<string, string>>(
    {}
  );
  const [waConsent, setWaConsent] = useState(false);

  const [isLoading, setIsLoading] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchDemoUsers()
      .then((list) => {
        if (!active) return;
        setUsers(list);
        if (list[0]) setSelectedUserId(list[0].id);
      })
      .catch((err) => {
        if (!active) return;
        setErrorMessage(
          err instanceof Error ? err.message : "Failed to load shoppers."
        );
      });
    return () => {
      active = false;
    };
  }, []);

  const loadAll = useCallback(async () => {
    if (!selectedUserId) return;
    setIsLoading(true);
    setErrorMessage(null);
    try {
      await ensureDemoLogin(selectedUserId);
      const [fetchedRules, fetchedStatus, fetchedNotifs] = await Promise.all([
        fetchWatchRules(selectedUserId),
        fetchWatchdogStatus(),
        fetchWatchdogNotifications(selectedUserId),
      ]);
      setRules(fetchedRules);
      setStatusInfo(fetchedStatus);
      setNotifications(fetchedNotifs);
      setEditTargetById((prev) => {
        const next = { ...prev };
        for (const r of fetchedRules) {
          if (!(r.id in next) && r.target_price) {
            next[r.id] = r.target_price;
          }
        }
        return next;
      });
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to load watchlist."
      );
    } finally {
      setIsLoading(false);
    }
  }, [selectedUserId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleInspectRule(rule: WatchRuleRead) {
    setSelectedRule(rule);
    setErrorMessage(null);
    try {
      const [ev, hist] = await Promise.all([
        fetchWatchRuleEvents(rule.id, selectedUserId),
        fetchProductPriceHistory(rule.product_id, rule.product_variant_id),
      ]);
      setRuleEvents(ev);
      setPriceHistory(hist);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to load price history."
      );
    }
  }

  async function handleRunPoll() {
    setIsBusy(true);
    setErrorMessage(null);
    try {
      const run = await triggerWatchdogPoll();
      setBanner(
        `Watchdog poll completed (${run.worker_id}): claimed ${run.rules_claimed}, processed ${run.rules_processed}, triggered ${run.alerts_triggered}.`
      );
      await loadAll();
      if (selectedRule) {
        await handleInspectRule(selectedRule);
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Poll failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handlePause(ruleId: string) {
    setIsBusy(true);
    try {
      await pauseWatchRule(ruleId, selectedUserId);
      setBanner("Watch rule paused.");
      await loadAll();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Pause failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleResume(ruleId: string) {
    setIsBusy(true);
    try {
      await resumeWatchRule(ruleId, selectedUserId);
      setBanner("Watch rule resumed.");
      await loadAll();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Resume failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleSaveTarget(ruleId: string) {
    const val = editTargetById[ruleId];
    if (!val || Number(val) <= 0) return;
    setIsBusy(true);
    try {
      await updateWatchRule(ruleId, {
        user_id: selectedUserId,
        target_price: val,
      });
      setBanner(`Target price updated to ₹${val}.`);
      await loadAll();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Update failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleDelete(ruleId: string) {
    setIsBusy(true);
    try {
      await deleteWatchRule(ruleId, selectedUserId);
      setBanner("Watch rule cancelled.");
      if (selectedRule?.id === ruleId) {
        setSelectedRule(null);
        setRuleEvents([]);
        setPriceHistory(null);
      }
      await loadAll();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Delete failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleToggleWhatsappConsent(nextVal: boolean) {
    if (!selectedUserId) return;
    setIsBusy(true);
    try {
      await setWatchdogWhatsappConsent({
        user_id: selectedUserId,
        granted: nextVal,
      });
      setWaConsent(nextVal);
      setBanner(
        nextVal
          ? "DPDP PRICE_ALERTS_WHATSAPP consent granted (simulated WhatsApp channel enabled)."
          : "DPDP PRICE_ALERTS_WHATSAPP consent revoked."
      );
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Consent update failed.");
    } finally {
      setIsBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
            <Bell className="h-6 w-6 text-primary" />
            Price-Drop &amp; Restock Watchdogs
          </h1>
          <p className="text-xs text-muted-foreground">
            User-controlled price target and restock alerts backed by durable
            PostgreSQL monitoring and deterministic guardrails.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            aria-label="Select shopper for watchlist"
            value={selectedUserId}
            onChange={(e) => setSelectedUserId(e.target.value)}
            className="rounded-md border bg-background px-2.5 py-1.5"
          >
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name}
              </option>
            ))}
          </select>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={isBusy || isLoading}
            onClick={() => void handleRunPoll()}
          >
            {isBusy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            Run Poll Cycle Now
          </Button>
          <Link href="/catalog">
            <Button size="sm">+ Watch Product in Catalog</Button>
          </Link>
        </div>
      </div>

      {/* Explicit Simulator & Auto-Order Disabled Disclosure */}
      <Card className="border-amber-500/40 bg-amber-50/60">
        <CardContent className="flex flex-wrap items-center justify-between gap-3 py-3 text-xs text-amber-900">
          <div className="space-y-1">
            <p className="flex items-center gap-1.5 font-semibold">
              <ShieldAlert className="h-4 w-4" />
              Local Monitoring Worker &amp; Auto-Order Safety Disclosure
            </p>
            <p>
              {statusInfo?.monitoring_disclosure ??
                "Local PostgreSQL-backed monitoring worker active. Auto-order execution is DISABLED (no live UPI AutoPay / payment mandate rail configured). Alerts never authorize purchases."}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant={statusInfo?.worker_running ? "default" : "secondary"}>
              <Activity className="mr-1 h-3 w-3" />
              Worker: {statusInfo?.worker_running ? "RUNNING" : "IDLE / MANUAL"}
            </Badge>
            <Badge variant="outline">
              Auto-Order:{" "}
              {statusInfo?.auto_order_payment_auth_enabled ? "ENABLED" : "DISABLED"}
            </Badge>
          </div>
        </CardContent>
      </Card>

      {/* DPDP WhatsApp Consent Control */}
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 py-3 text-xs">
          <div>
            <p className="font-semibold">
              DPDP Purpose-Specific WhatsApp Alert Consent (PRICE_ALERTS_WHATSAPP)
            </p>
            <p className="text-muted-foreground">
              In-app alerts are always delivered for active rules. Simulated
              WhatsApp alerts require explicit consent and can be revoked anytime.
            </p>
          </div>
          <label className="flex items-center gap-2 font-medium">
            <input
              type="checkbox"
              checked={waConsent}
              disabled={isBusy}
              onChange={(e) => void handleToggleWhatsappConsent(e.target.checked)}
              className="rounded border"
            />
            <span>Allow WhatsApp Price/Restock Alerts (Simulated)</span>
          </label>
        </CardContent>
      </Card>

      {banner && (
        <div className="rounded-md border border-emerald-500/40 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
          {banner}
        </div>
      )}
      {errorMessage && (
        <div className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="h-4 w-4" />
          {errorMessage}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_400px]">
        {/* Watch Rules List */}
        <div className="space-y-3">
          <h2 className="text-sm font-semibold">
            Your Watch Rules ({rules.length})
          </h2>
          {isLoading ? (
            <div className="h-40 animate-pulse rounded-lg border bg-muted/40" />
          ) : rules.length === 0 ? (
            <Card className="border-dashed">
              <CardContent className="py-10 text-center text-xs text-muted-foreground">
                No price-drop or restock watch rules yet. Open the{" "}
                <Link href="/catalog" className="text-primary underline">
                  Catalog
                </Link>{" "}
                to watch any product.
              </CardContent>
            </Card>
          ) : (
            rules.map((r) => (
              <Card key={r.id}>
                <CardHeader className="pb-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-sm">
                      {r.product_name ?? r.product_id}
                    </CardTitle>
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline">{r.rule_type}</Badge>
                      <Badge
                        variant={
                          r.status === "TRIGGERED"
                            ? "default"
                            : r.status === "ACTIVE"
                              ? "secondary"
                              : "outline"
                        }
                      >
                        {r.status}
                      </Badge>
                    </div>
                  </div>
                  <CardDescription className="text-xs">
                    {r.variant_name ? `${r.variant_name} · ` : ""}
                    {r.merchant_name
                      ? `Merchant: ${r.merchant_name}`
                      : "All verified merchants"}{" "}
                    · Channels: {r.notification_channels.join(", ")}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="space-y-0.5">
                      {r.target_price && (
                        <p>
                          <strong>Target Price:</strong> ₹{r.target_price} INR
                        </p>
                      )}
                      <p className="text-muted-foreground">
                        Last checked:{" "}
                        {r.last_checked_price
                          ? `₹${r.last_checked_price}`
                          : "Pending"}{" "}
                        · Stock:{" "}
                        {r.last_in_stock === null
                          ? "Unknown"
                          : r.last_in_stock
                            ? "In stock"
                            : "Out of stock"}{" "}
                        · Triggers: {r.trigger_count}
                      </p>
                    </div>

                    {r.rule_type !== "RESTOCK" &&
                      r.status !== "CANCELLED" &&
                      r.status !== "EXPIRED" && (
                        <div className="flex items-center gap-1.5">
                          <input
                            type="number"
                            aria-label={`Target price for ${r.product_name}`}
                            value={editTargetById[r.id] ?? r.target_price ?? ""}
                            onChange={(e) =>
                              setEditTargetById((prev) => ({
                                ...prev,
                                [r.id]: e.target.value,
                              }))
                            }
                            className="w-24 rounded border bg-background px-2 py-1 text-xs"
                          />
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={isBusy}
                            onClick={() => void handleSaveTarget(r.id)}
                          >
                            Update ₹
                          </Button>
                        </div>
                      )}
                  </div>

                  <div className="flex flex-wrap gap-1.5 border-t pt-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void handleInspectRule(r)}
                    >
                      <History className="h-3.5 w-3.5" />
                      Price History &amp; Events
                    </Button>
                    {r.status === "ACTIVE" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={isBusy}
                        onClick={() => void handlePause(r.id)}
                      >
                        <Pause className="h-3.5 w-3.5" />
                        Pause
                      </Button>
                    )}
                    {(r.status === "PAUSED" || r.status === "TRIGGERED") && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={isBusy}
                        onClick={() => void handleResume(r.id)}
                      >
                        <Play className="h-3.5 w-3.5" />
                        Resume
                      </Button>
                    )}
                    {r.status !== "CANCELLED" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={isBusy}
                        onClick={() => void handleDelete(r.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-destructive" />
                        Delete
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            ))
          )}
        </div>

        {/* Right Rail: Price History, Trigger Explanations & Notifications */}
        <div className="space-y-4">
          {selectedRule && priceHistory && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">
                  Price History — {priceHistory.product_name}
                </CardTitle>
                <CardDescription className="text-xs">
                  {priceHistory.recommendation}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="grid grid-cols-3 gap-2 rounded bg-muted/40 p-2 text-center">
                  <div>
                    <p className="text-[10px] text-muted-foreground">Min</p>
                    <p className="font-bold">
                      ₹{priceHistory.historical_min_price_inr ?? "—"}
                    </p>
                  </div>
                  <div>
                    <p className="text-[10px] text-muted-foreground">Avg</p>
                    <p className="font-bold">
                      ₹{priceHistory.historical_avg_price_inr ?? "—"}
                    </p>
                  </div>
                  <div>
                    <p className="text-[10px] text-muted-foreground">Live</p>
                    <p className="font-bold text-emerald-700">
                      ₹{priceHistory.current_lowest_price_inr ?? "—"}
                    </p>
                  </div>
                </div>

                <div className="space-y-1">
                  <p className="font-semibold">Recent Trigger &amp; Poll Events</p>
                  {ruleEvents.slice(0, 6).map((ev) => (
                    <div
                      key={ev.id}
                      className="rounded border bg-background px-2 py-1.5 text-[11px]"
                    >
                      <span className="font-mono font-semibold">
                        {ev.event_type}
                      </span>
                      <p className="text-muted-foreground">
                        {ev.trigger_reason}
                      </p>
                    </div>
                  ))}
                </div>
                <p className="text-[10px] text-muted-foreground">
                  {priceHistory.advisory_only_notice}
                </p>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">
                Watchdog Notification Delivery ({notifications.length})
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              {notifications.length === 0 ? (
                <p className="text-muted-foreground">
                  No price-drop or restock alerts dispatched yet.
                </p>
              ) : (
                notifications.slice(0, 8).map((n) => (
                  <div key={n.id} className="rounded border p-2 text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold">{n.title}</span>
                      <Badge variant="outline" className="text-[10px]">
                        {n.channel} · {n.status}
                        {n.simulated ? " (Sim)" : ""}
                      </Badge>
                    </div>
                    <p className="mt-0.5 text-muted-foreground">{n.body}</p>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
