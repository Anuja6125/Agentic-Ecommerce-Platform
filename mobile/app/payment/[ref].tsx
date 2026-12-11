import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useState } from "react";
import { Alert, ScrollView, StyleSheet, Text, View } from "react-native";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  ErrorView,
  LoadingView,
  SimulatorBanner,
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  fetchUpiReceipt,
  triggerSandboxUpiWebhook,
  verifyUpiReturn,
} from "@/lib/commerce-api";
import { launchNativeUpiIntent } from "@/lib/upi-deeplink";

export default function UpiPaymentStatusScreen() {
  const { ref } = useLocalSearchParams<{ ref: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const { userId } = useSession();

  const [busy, setBusy] = useState(false);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [lastEventId, setLastEventId] = useState<string | null>(null);

  const paymentRef = String(ref || "");

  const receiptQuery = useQuery({
    queryKey: ["upi-receipt", paymentRef, userId],
    queryFn: () => fetchUpiReceipt(paymentRef, userId!),
    enabled: Boolean(paymentRef && userId),
  });

  const handleOpenUpiApp = async () => {
    const uri = receiptQuery.data?.intent_uri;
    if (!uri) return;
    const launched = await launchNativeUpiIntent(uri);
    if (!launched.opened) {
      setStatusNote(
        launched.fallbackReason ||
          "No UPI app available; verify using server-side status below."
      );
    } else {
      setStatusNote(
        "Opened native UPI app. Return to this screen and verify server-side status."
      );
    }
  };

  const handleVerifyReturn = async () => {
    if (!userId) return;
    setBusy(true);
    try {
      const res = await verifyUpiReturn(paymentRef, userId, "SUCCESS");
      setStatusNote(
        `${res.message} (client_redirect_trusted=${String(res.client_redirect_trusted)})`
      );
      await receiptQuery.refetch();
      await qc.invalidateQueries({ queryKey: ["universal-cart"] });
      await qc.invalidateQueries({ queryKey: ["orders"] });
    } catch (err) {
      Alert.alert(
        "Verification Failed",
        err instanceof Error ? err.message : "Could not check payment status."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleSandboxWebhook = async (
    eventType: "payment.captured" | "payment.failed" | "payment.expired",
    replay = false
  ) => {
    if (!userId) return;
    setBusy(true);
    try {
      const evtId =
        replay && lastEventId ? lastEventId : `mob_evt_${Date.now()}`;
      const res = await triggerSandboxUpiWebhook({
        payment_reference: paymentRef,
        user_id: userId,
        event_type: eventType,
        event_id: evtId,
      });
      setLastEventId(evtId);
      setStatusNote(
        `Webhook ${res.event_type} -> ${res.processing_status} (sig_verified=${String(
          res.signature_verified
        )}, duplicate=${String(res.duplicate_event)}): ${res.message}`
      );
      await receiptQuery.refetch();
      await qc.invalidateQueries({ queryKey: ["universal-cart"] });
      await qc.invalidateQueries({ queryKey: ["orders"] });
    } catch (err) {
      Alert.alert(
        "Webhook Error",
        err instanceof Error ? err.message : "Sandbox webhook failed."
      );
    } finally {
      setBusy(false);
    }
  };

  if (receiptQuery.isLoading) {
    return <LoadingView label="Fetching verified payment status..." />;
  }
  if (receiptQuery.isError || !receiptQuery.data) {
    return (
      <View style={styles.container}>
        <ErrorView
          message={receiptQuery.error?.message || "Payment not found."}
          onRetry={() => void receiptQuery.refetch()}
        />
      </View>
    );
  }

  const p = receiptQuery.data;
  const tone =
    p.status === "CAPTURED"
      ? "success"
      : p.status === "PENDING"
        ? "warning"
        : "danger";

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <SimulatorBanner text={p.sandbox_disclosure} />

      <Card>
        <View style={styles.rowBetween}>
          <Text style={styles.ref}>{p.payment_reference}</Text>
          <Badge label={p.status} tone={tone} />
        </View>
        <Text style={styles.amount}>₹{p.amount_inr} INR</Text>
        <Text style={styles.meta}>
          Provider: {p.provider} · Flow: {p.upi_flow || "UPI"}
          {p.upi_app ? ` · App: ${p.upi_app}` : ""}
          {p.upi_vpa_masked ? ` · VPA: ${p.upi_vpa_masked}` : ""}
        </Text>
        {p.order_number && (
          <Text style={styles.orderLine}>Confirmed Order: {p.order_number}</Text>
        )}
        {p.failure_reason && (
          <Text style={styles.failLine}>Failure: {p.failure_reason}</Text>
        )}
        {p.intent_uri && (
          <Text style={styles.uriBox} numberOfLines={3}>
            {p.intent_uri}
          </Text>
        )}
      </Card>

      {statusNote && (
        <Card style={{ backgroundColor: "#F0FDFA", borderColor: "#99F6E4" }}>
          <Text style={styles.note}>{statusNote}</Text>
        </Card>
      )}

      {p.status === "PENDING" && (
        <Card>
          <Text style={styles.sectionTitle}>Payment Actions</Text>
          <View style={{ gap: 8 }}>
            {p.intent_uri && (
              <ActionButton
                title="Open Native UPI App Deep-Link"
                onPress={() => void handleOpenUpiApp()}
              />
            )}
            <ActionButton
              title="Verify Server Status After Return"
              variant="outline"
              loading={busy}
              onPress={() => void handleVerifyReturn()}
            />
            {p.is_sandbox && (
              <>
                <ActionButton
                  title="Sandbox: Verify Capture Webhook"
                  loading={busy}
                  onPress={() => void handleSandboxWebhook("payment.captured")}
                />
                <View style={styles.row}>
                  <View style={{ flex: 1 }}>
                    <ActionButton
                      title="Simulate Fail"
                      variant="danger"
                      disabled={busy}
                      onPress={() => void handleSandboxWebhook("payment.failed")}
                    />
                  </View>
                  <View style={{ flex: 1 }}>
                    <ActionButton
                      title="Simulate Expire"
                      variant="outline"
                      disabled={busy}
                      onPress={() => void handleSandboxWebhook("payment.expired")}
                    />
                  </View>
                </View>
              </>
            )}
          </View>
        </Card>
      )}

      {p.status === "CAPTURED" && (
        <Card>
          <View style={{ gap: 8 }}>
            <ActionButton
              title="Track Confirmed Order"
              onPress={() => router.replace("/(tabs)/orders")}
            />
            {p.is_sandbox && (
              <ActionButton
                title="Replay Webhook (Verify Zero Duplicate Orders)"
                variant="outline"
                loading={busy}
                onPress={() =>
                  void handleSandboxWebhook("payment.captured", true)
                }
              />
            )}
          </View>
        </Card>
      )}

      {(p.status === "FAILED" || p.status === "EXPIRED") && (
        <ActionButton
          title="Return to Cart & Retry Checkout"
          onPress={() => router.replace("/(tabs)/cart")}
        />
      )}

      <Card>
        <Text style={styles.sectionTitle}>
          Immutable Payment Ledger ({p.ledger_events.length})
        </Text>
        {p.ledger_events.map((ev) => (
          <View key={ev.id} style={styles.ledgerRow}>
            <Text style={styles.ledgerType}>{ev.event_type}</Text>
            <Text style={styles.ledgerMeta}>
              {ev.to_status} · ₹{ev.amount}
            </Text>
          </View>
        ))}
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  ref: { fontSize: 13, fontWeight: "700", color: COLORS.text },
  amount: { fontSize: 24, fontWeight: "800", color: COLORS.text, marginVertical: 6 },
  meta: { fontSize: 12, color: COLORS.muted },
  orderLine: { fontSize: 13, fontWeight: "700", color: COLORS.success, marginTop: 6 },
  failLine: { fontSize: 12, color: COLORS.danger, marginTop: 6 },
  uriBox: {
    marginTop: 8,
    padding: 8,
    borderRadius: 6,
    backgroundColor: "#F1F5F9",
    fontSize: 10,
    color: COLORS.text,
  },
  note: { fontSize: 12, color: COLORS.text, lineHeight: 17 },
  sectionTitle: { fontSize: 14, fontWeight: "700", color: COLORS.text, marginBottom: 8 },
  row: { flexDirection: "row", gap: 8 },
  ledgerRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingVertical: 5,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
  ledgerType: { fontSize: 11, fontWeight: "600", color: COLORS.text },
  ledgerMeta: { fontSize: 11, color: COLORS.muted },
});
