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
  deleteWatchRule,
  fetchPriceHistory,
  fetchWatchRules,
  pauseWatchRule,
  resumeWatchRule,
} from "@/lib/commerce-api";
import type { ProductPriceHistoryResponse } from "@/types/api";

export default function WatchlistScreen() {
  const { userId } = useSession();
  const [history, setHistory] = useState<ProductPriceHistoryResponse | null>(
    null
  );
  const [busyId, setBusyId] = useState<string | null>(null);

  const rulesQuery = useQuery({
    queryKey: ["watch-rules", userId],
    queryFn: () => fetchWatchRules(userId!),
    enabled: Boolean(userId),
  });

  useFocusEffect(
    useCallback(() => {
      if (userId) {
        void rulesQuery.refetch();
      }
    }, [userId, rulesQuery.refetch])
  );

  const runAction = async (ruleId: string, fn: () => Promise<unknown>) => {
    setBusyId(ruleId);
    try {
      await fn();
      await rulesQuery.refetch();
    } catch (err) {
      Alert.alert(
        "Watchlist Error",
        err instanceof Error ? err.message : "Action failed."
      );
    } finally {
      setBusyId(null);
    }
  };

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <SimulatorBanner text="Price-drop and restock alerts are strictly advisory. Auto-order purchase execution remains DISABLED (`auto_order_payment_auth_enabled=false`) and never charges your account." />

      {history && (
        <Card style={{ backgroundColor: "#F0FDFA", borderColor: "#99F6E4" }}>
          <Text style={styles.title}>{history.product_name}</Text>
          <Text style={styles.meta}>
            Current Lowest: ₹{history.current_lowest_price_inr ?? "N/A"} ·
            Historical Min: ₹{history.historical_min_price_inr ?? "N/A"}
          </Text>
          <Badge label={`Signal: ${history.recommendation}`} tone="primary" />
          <Text style={styles.small}>{history.advisory_only_notice}</Text>
        </Card>
      )}

      {rulesQuery.isLoading ? (
        <LoadingView label="Loading watch rules..." />
      ) : rulesQuery.isError ? (
        <ErrorView
          message={rulesQuery.error.message}
          onRetry={() => void rulesQuery.refetch()}
        />
      ) : !rulesQuery.data?.length ? (
        <EmptyView
          title="No Price or Restock Alerts"
          subtitle="Tap 'Watch Price/Stock' on any product in Discover to start monitoring."
        />
      ) : (
        rulesQuery.data.map((rule) => (
          <Card key={rule.id}>
            <View style={styles.rowBetween}>
              <Text style={styles.title}>
                {rule.product_name || rule.product_id.slice(0, 8)}
              </Text>
              <Badge
                label={rule.status}
                tone={
                  rule.status === "TRIGGERED"
                    ? "success"
                    : rule.status === "ACTIVE"
                      ? "primary"
                      : "default"
                }
              />
            </View>
            <Text style={styles.meta}>
              Rule: {rule.rule_type}
              {rule.target_price ? ` · Target ≤ ₹${rule.target_price}` : ""} ·
              Last Checked: ₹{rule.last_checked_price ?? "Pending"} · Triggers:{" "}
              {rule.trigger_count}
            </Text>
            <View style={styles.row}>
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="History"
                  variant="outline"
                  onPress={async () => {
                    const h = await fetchPriceHistory(rule.product_id);
                    setHistory(h);
                  }}
                />
              </View>
              {rule.status === "ACTIVE" ? (
                <View style={{ flex: 1 }}>
                  <ActionButton
                    title="Pause"
                    variant="outline"
                    loading={busyId === rule.id}
                    onPress={() =>
                      void runAction(rule.id, () =>
                        pauseWatchRule(rule.id, userId!)
                      )
                    }
                  />
                </View>
              ) : rule.status === "PAUSED" ? (
                <View style={{ flex: 1 }}>
                  <ActionButton
                    title="Resume"
                    loading={busyId === rule.id}
                    onPress={() =>
                      void runAction(rule.id, () =>
                        resumeWatchRule(rule.id, userId!)
                      )
                    }
                  />
                </View>
              ) : null}
              <View style={{ flex: 1 }}>
                <ActionButton
                  title="Delete"
                  variant="danger"
                  disabled={busyId === rule.id}
                  onPress={() =>
                    void runAction(rule.id, () =>
                      deleteWatchRule(rule.id, userId!)
                    )
                  }
                />
              </View>
            </View>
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
  title: { fontSize: 15, fontWeight: "700", color: COLORS.text, flex: 1 },
  meta: { fontSize: 12, color: COLORS.muted, marginVertical: 6 },
  small: { fontSize: 11, color: COLORS.muted, marginTop: 6 },
  row: { flexDirection: "row", gap: 8, marginTop: 4 },
});
