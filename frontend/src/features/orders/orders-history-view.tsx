"use client";

import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  ExternalLink,
  Loader2,
  Package,
  RefreshCw,
  ShieldAlert,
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
import {
  fetchGrievances,
  fetchNotifications,
  fetchOrders,
  markNotificationRead,
} from "@/features/orders/api";
import { ApiError } from "@/lib/api-client";
import { ensureDemoLogin } from "@/lib/auth";
import type {
  DemoUserSummary,
  GrievanceRecord,
  NotificationRecord,
  OrderSummary,
} from "@/types/api";

function statusVariant(
  status: string
): "default" | "secondary" | "destructive" | "outline" {
  if (["DELIVERED", "REFUNDED", "RESOLVED", "CLOSED"].includes(status)) {
    return "default";
  }
  if (["CANCELLED", "ESCALATED", "FAILED", "REJECTED"].includes(status)) {
    return "destructive";
  }
  return "secondary";
}

export function OrdersHistoryView() {
  const [users, setUsers] = useState<DemoUserSummary[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string>("");
  const [orders, setOrders] = useState<OrderSummary[]>([]);
  const [grievances, setGrievances] = useState<GrievanceRecord[]>([]);
  const [notifications, setNotifications] = useState<NotificationRecord[]>([]);
  const [unreadCount, setUnreadCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchDemoUsers()
      .then((list) => {
        if (!active) return;
        setUsers(list);
        const first = list[0];
        if (first && !selectedUserId) {
          setSelectedUserId(first.id);
        }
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
  }, [selectedUserId]);

  const loadWorkspace = useCallback(async (userId: string) => {
    if (!userId) return;
    setLoading(true);
    setErrorMessage(null);
    try {
      const [ordersRes, notifRes, igmRes] = await Promise.all([
        fetchOrders(userId),
        fetchNotifications(userId),
        fetchGrievances({ userId }),
      ]);
      setOrders(ordersRes.orders);
      setNotifications(notifRes.notifications);
      setUnreadCount(notifRes.unread_count);
      setGrievances(igmRes.issues);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Unable to load post-purchase order data.");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedUserId) {
      void ensureDemoLogin(selectedUserId).then(() =>
        loadWorkspace(selectedUserId)
      );
    }
  }, [selectedUserId, loadWorkspace]);

  const handleMarkRead = async (notifId: string) => {
    if (!selectedUserId) return;
    try {
      await markNotificationRead(notifId, selectedUserId);
      await loadWorkspace(selectedUserId);
    } catch {
      // ignore transient error
    }
  };

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            Orders, Tracking &amp; Customer Resolution
          </h1>
          <p className="text-sm text-muted-foreground">
            Deterministic order lifecycle, multi-merchant tracking (simulated),
            returns, refunds, ONDC IGM grievances (simulated), and proactive
            notifications.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="shopper-select" className="text-xs font-medium">
            Shopper:
          </label>
          <select
            id="shopper-select"
            value={selectedUserId}
            onChange={(e) => setSelectedUserId(e.target.value)}
            className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
          >
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name} ({u.email})
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void loadWorkspace(selectedUserId)}
            disabled={loading || !selectedUserId}
          >
            {loading ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
            )}
            Refresh
          </Button>
        </div>
      </div>

      {errorMessage && (
        <div className="flex items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Package className="h-4 w-4" />
                Order History ({orders.length})
              </CardTitle>
              <CardDescription>
                Open any order to inspect multi-merchant shipments, cancel,
                return/exchange, initiate refunds, or open an ONDC IGM issue.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {orders.length === 0 ? (
                <div className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
                  No orders found for this shopper yet. Complete a sandbox
                  checkout on the{" "}
                  <Link href="/checkout" className="underline">
                    Checkout page
                  </Link>{" "}
                  to create one.
                </div>
              ) : (
                orders.map((order) => (
                  <div
                    key={order.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-4 transition hover:bg-muted/30"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold">
                          {order.order_number}
                        </span>
                        <Badge variant={statusVariant(order.status)}>
                          {order.status}
                        </Badge>
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {order.item_count} item(s) • {order.shipment_count}{" "}
                        shipment(s) • Placed{" "}
                        {new Date(order.created_at).toLocaleString("en-IN")}
                      </p>
                    </div>
                    <div className="flex items-center gap-4">
                      <div className="text-right">
                        <p className="text-sm font-bold">
                          ₹{Number(order.total_amount).toLocaleString("en-IN", { minimumFractionDigits: 2 })}
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          GST ₹{order.gst_amount}
                        </p>
                      </div>
                      <Link
                        href={`/orders/${order.id}?user_id=${encodeURIComponent(selectedUserId)}`}
                        className="inline-flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground transition hover:bg-primary/90"
                      >
                        Manage Order
                        <ExternalLink className="h-3 w-3" />
                      </Link>
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <ShieldAlert className="h-4 w-4" />
                ONDC IGM-Compatible Grievances ({grievances.length})
              </CardTitle>
              <CardDescription>
                Local IGM simulator active — grievances are not transmitted to a
                live ONDC network node.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {grievances.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No grievances filed for this shopper.
                </p>
              ) : (
                grievances.map((issue) => (
                  <div
                    key={issue.id}
                    className="rounded-lg border p-3 text-xs space-y-1.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold">
                          {issue.issue_number}
                        </span>
                        <Badge variant={statusVariant(issue.status)}>
                          {issue.status}
                        </Badge>
                        <Badge variant="outline">{issue.category}</Badge>
                        {issue.simulated && (
                          <Badge variant="secondary">Simulated IGM</Badge>
                        )}
                      </div>
                      <Link
                        href={`/orders/${issue.order_id}?user_id=${encodeURIComponent(selectedUserId)}`}
                        className="text-primary underline"
                      >
                        View Order
                      </Link>
                    </div>
                    <p className="text-muted-foreground">{issue.description}</p>
                    <p className="text-[11px] text-muted-foreground">
                      Response SLA:{" "}
                      {new Date(issue.response_due_at).toLocaleString("en-IN")}{" "}
                      • Resolution SLA:{" "}
                      {new Date(issue.resolution_due_at).toLocaleString("en-IN")}
                    </p>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center justify-between text-base">
                <span className="flex items-center gap-2">
                  <Bell className="h-4 w-4" />
                  Proactive Notifications
                </span>
                {unreadCount > 0 && (
                  <Badge variant="default">{unreadCount} unread</Badge>
                )}
              </CardTitle>
              <CardDescription>
                Deduplicated in-app &amp; consent-gated WhatsApp (simulated)
                lifecycle updates.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2.5 max-h-[600px] overflow-y-auto">
              {notifications.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  No notifications yet.
                </p>
              ) : (
                notifications.map((n) => (
                  <div
                    key={n.id}
                    className={`rounded-md border p-3 text-xs space-y-1 ${
                      n.status === "READ" ? "bg-muted/20 opacity-75" : "bg-background"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold">{n.title}</span>
                      <div className="flex items-center gap-1">
                        <Badge variant="outline" className="text-[10px]">
                          {n.channel}
                        </Badge>
                        {n.simulated && (
                          <Badge variant="secondary" className="text-[10px]">
                            Simulated
                          </Badge>
                        )}
                      </div>
                    </div>
                    <p className="text-muted-foreground">{n.body}</p>
                    <div className="flex items-center justify-between pt-1 text-[10px] text-muted-foreground">
                      <span>
                        {new Date(n.created_at).toLocaleString("en-IN")}
                      </span>
                      {n.status !== "READ" ? (
                        <button
                          type="button"
                          onClick={() => void handleMarkRead(n.id)}
                          className="inline-flex items-center gap-1 text-primary hover:underline"
                        >
                          <CheckCircle2 className="h-3 w-3" />
                          Mark read
                        </button>
                      ) : (
                        <span>Read</span>
                      )}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </main>
  );
}
