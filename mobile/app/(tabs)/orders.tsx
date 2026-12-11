import { useQuery } from "@tanstack/react-query";
import { useFocusEffect } from "expo-router";
import React, { useCallback, useState } from "react";
import { Alert, ScrollView, StyleSheet, Text, View } from "react-native";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  EmptyView,
  ErrorView,
  LoadingView,
  SimulatorBanner,
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  cancelOrder,
  fetchOrders,
  fetchOrderTracking,
  requestOrderRefund,
  requestReturn,
} from "@/lib/commerce-api";
import type { OrderTrackingResponse } from "@/types/api";

export default function OrdersAndSupportScreen() {
  const { userId } = useSession();
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const [tracking, setTracking] = useState<OrderTrackingResponse | null>(null);
  const [busy, setBusy] = useState(false);

  const ordersQuery = useQuery({
    queryKey: ["orders", userId],
    queryFn: () => fetchOrders(userId!),
    enabled: Boolean(userId),
  });

  useFocusEffect(
    useCallback(() => {
      if (userId) {
        void ordersQuery.refetch();
      }
    }, [userId, ordersQuery.refetch])
  );

  const handleTrack = async (orderId: string) => {
    if (!userId) return;
    setSelectedOrderId(orderId);
    setBusy(true);
    try {
      const trk = await fetchOrderTracking(orderId, userId);
      setTracking(trk);
    } catch (err) {
      Alert.alert(
        "Tracking Error",
        err instanceof Error ? err.message : "Could not load tracking."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async (orderId: string) => {
    if (!userId) return;
    Alert.alert(
      "Confirm Cancellation",
      "Are you sure you want to cancel this order?",
      [
        { text: "Keep Order", style: "cancel" },
        {
          text: "Cancel Order",
          style: "destructive",
          onPress: async () => {
            setBusy(true);
            try {
              const res = await cancelOrder(orderId, {
                user_id: userId,
                reason: "Buyer requested cancellation on mobile app",
                idempotency_key: `mob_canc_${orderId}_${Date.now()}`,
              });
              Alert.alert(
                "Order Cancelled",
                `Status: ${res.order_status}. Eligible refund: ₹${res.refundable_amount}`
              );
              await ordersQuery.refetch();
            } catch (err) {
              Alert.alert(
                "Cancellation Blocked",
                err instanceof Error ? err.message : "Not eligible."
              );
            } finally {
              setBusy(false);
            }
          },
        },
      ]
    );
  };

  const handleReturn = async (orderId: string) => {
    if (!userId) return;
    setBusy(true);
    try {
      const res = await requestReturn(orderId, {
        user_id: userId,
        return_type: "RETURN",
        reason_code: "SIZE_ISSUE",
        reason_details: "Size did not fit as expected",
        idempotency_key: `mob_ret_${orderId}_${Date.now()}`,
      });
      Alert.alert(
        "Return Submitted",
        `Return ${res.return_number} (${res.status}) created.`
      );
      await ordersQuery.refetch();
    } catch (err) {
      Alert.alert(
        "Return Not Eligible",
        err instanceof Error ? err.message : "Return failed."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRefund = async (orderId: string) => {
    if (!userId) return;
    setBusy(true);
    try {
      const res = await requestOrderRefund(orderId, {
        user_id: userId,
        reason: "Mobile shopper refund request",
        idempotency_key: `mob_rf_${orderId}_${Date.now()}`,
      });
      Alert.alert(
        "Refund Processed",
        `Refund ₹${res.amount} status: ${res.status}`
      );
      await ordersQuery.refetch();
    } catch (err) {
      Alert.alert(
        "Refund Error",
        err instanceof Error ? err.message : "Refund failed."
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <SimulatorBanner text="Carrier tracking events, reverse pickups, and refunds run through local sandbox adapters unless live PSP/logistics credentials are configured." />

      {ordersQuery.isLoading ? (
        <LoadingView label="Loading order history..." />
      ) : ordersQuery.isError ? (
        <ErrorView
          message={ordersQuery.error.message}
          onRetry={() => void ordersQuery.refetch()}
        />
      ) : !ordersQuery.data?.orders.length ? (
        <EmptyView
          title="No Orders Yet"
          subtitle="Complete a sandbox UPI checkout to see order tracking and resolution options."
        />
      ) : (
        ordersQuery.data.orders.map((ord) => (
          <Card key={ord.id}>
            <View style={styles.rowBetween}>
              <Text style={styles.orderNum}>{ord.order_number}</Text>
              <Badge label={ord.status} tone="primary" />
            </View>
            <Text style={styles.meta}>
              ₹{ord.total_amount} · {ord.item_count} item(s) ·{" "}
              {ord.shipment_count} shipment(s)
            </Text>
            <View style={styles.actions}>
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="Track"
                  variant="outline"
                  loading={busy && selectedOrderId === ord.id}
                  onPress={() => void handleTrack(ord.id)}
                />
              </View>
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="Cancel"
                  variant="danger"
                  disabled={busy || ord.status === "CANCELLED" || ord.status === "DELIVERED"}
                  onPress={() => void handleCancel(ord.id)}
                />
              </View>
            </View>
            <View style={[styles.actions, { marginTop: 6 }]}>
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="Return"
                  variant="outline"
                  disabled={
                    busy ||
                    ord.status === "CANCELLED" ||
                    ord.status === "REFUNDED"
                  }
                  onPress={() => void handleReturn(ord.id)}
                />
              </View>
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="Refund"
                  variant="outline"
                  disabled={busy}
                  onPress={() => void handleRefund(ord.id)}
                />
              </View>
            </View>

            {tracking && selectedOrderId === ord.id && (
              <View style={styles.trackBox}>
                <Text style={styles.trackHeading}>
                  Shipments ({tracking.shipments.length})
                </Text>
                {tracking.shipments.map((s) => (
                  <Text key={s.id} style={styles.trackLine}>
                    • {s.merchant_name || "Merchant"} — {s.status} (
                    {s.tracking_number || "Pending AWB"})
                  </Text>
                ))}
                <Text style={[styles.trackHeading, { marginTop: 6 }]}>
                  Timeline ({tracking.timeline.length})
                </Text>
                {tracking.timeline.slice(-5).map((ev) => (
                  <Text key={ev.id} style={styles.trackLine}>
                    {ev.event_type}: {ev.description || "Recorded"}
                  </Text>
                ))}
              </View>
            )}
          </Card>
        ))
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  orderNum: { fontSize: 15, fontWeight: "700", color: COLORS.text },
  meta: { fontSize: 12, color: COLORS.muted, marginVertical: 6 },
  actions: { flexDirection: "row", gap: 8 },
  trackBox: {
    marginTop: 10,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
  trackHeading: { fontSize: 12, fontWeight: "700", color: COLORS.text },
  trackLine: { fontSize: 11, color: COLORS.muted, marginTop: 2 },
});
