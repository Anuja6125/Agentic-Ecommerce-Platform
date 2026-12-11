import { useQuery } from "@tanstack/react-query";
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useState } from "react";
import {
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from "react-native";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  ErrorView,
  SimulatorBanner,
} from "@/components/ui";
import { buildPaymentReturnUrl } from "@/config/env";
import { useSession } from "@/context/session-context";
import {
  cancelCheckoutSession,
  createCheckoutSession,
  fetchPaymentProviders,
  initiateUpiCollect,
  initiateUpiIntent,
} from "@/lib/commerce-api";
import type { CheckoutSessionResponse, UpiAppChoice } from "@/types/api";

function makeKey(prefix: string): string {
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

export default function CheckoutConfirmationScreen() {
  const router = useRouter();
  const { coupons } = useLocalSearchParams<{ coupons?: string }>();
  const { userId } = useSession();

  const [snapshot, setSnapshot] = useState<CheckoutSessionResponse | null>(null);
  const [explicitConfirm, setExplicitConfirm] = useState(false);
  const [upiMode, setUpiMode] = useState<"UPI_INTENT" | "UPI_COLLECT">(
    "UPI_INTENT"
  );
  const [upiApp, setUpiApp] = useState<UpiAppChoice>("GPAY");
  const [vpaInput, setVpaInput] = useState("aarav.sharma@okhdfcbank");
  const [busy, setBusy] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);

  const providersQuery = useQuery({
    queryKey: ["payment-providers"],
    queryFn: fetchPaymentProviders,
  });

  const handleLockSnapshot = async () => {
    if (!userId) return;
    setBusy(true);
    setErrorText(null);
    try {
      const couponCodes = coupons
        ? coupons
            .split(",")
            .map((c) => c.trim())
            .filter(Boolean)
        : undefined;
      const created = await createCheckoutSession({
        user_id: userId,
        coupon_codes: couponCodes,
        auto_optimize_coupons: true,
        idempotency_key: makeKey("mob_chk"),
      });
      setSnapshot(created);
      setExplicitConfirm(false);
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "Could not lock checkout snapshot."
      );
    } finally {
      setBusy(false);
    }
  };

  const handlePayNow = async () => {
    if (!userId || !snapshot || !explicitConfirm) return;
    if (upiMode === "UPI_COLLECT") {
      const cleanedVpa = vpaInput.trim();
      if (!/^[a-zA-Z0-9._-]{2,}@[a-zA-Z0-9]{2,}$/.test(cleanedVpa)) {
        setErrorText(
          "Please enter a valid UPI ID / VPA (for example, name@okhdfcbank)."
        );
        return;
      }
    }
    setBusy(true);
    setErrorText(null);
    try {
      const payment =
        upiMode === "UPI_INTENT"
          ? await initiateUpiIntent({
              user_id: userId,
              checkout_id: snapshot.checkout_id,
              idempotency_key: makeKey("mob_upi_int"),
              provider: "local_sandbox",
              upi_app: upiApp,
              expected_amount_inr: snapshot.total_amount,
              explicit_user_confirmation: true,
              confirmation_actor: "USER",
              return_url: buildPaymentReturnUrl(snapshot.checkout_number),
            })
          : await initiateUpiCollect({
              user_id: userId,
              checkout_id: snapshot.checkout_id,
              vpa: vpaInput.trim(),
              idempotency_key: makeKey("mob_upi_col"),
              provider: "local_sandbox",
              expected_amount_inr: snapshot.total_amount,
              explicit_user_confirmation: true,
              confirmation_actor: "USER",
            });

      router.replace(`/payment/${encodeURIComponent(payment.payment_reference)}`);
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "UPI payment initiation failed."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (!userId || !snapshot) return;
    setBusy(true);
    try {
      const cancelled = await cancelCheckoutSession(snapshot.checkout_id, userId);
      setSnapshot(cancelled);
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "Cancel failed."
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <SimulatorBanner text="Sandbox UPI Payment Engine active (local_sandbox). No real money is debited, UPI PINs are never collected, RuPay CC on UPI is unsupported, and UPI AutoPay is disabled." />

      {errorText && (
        <ErrorView message={errorText} onRetry={() => setErrorText(null)} />
      )}

      {!snapshot ? (
        <Card>
          <Text style={styles.title}>Step 1: Lock Deterministic Checkout Snapshot</Text>
          <Text style={styles.sub}>
            The backend revalidates live PostgreSQL prices, stock reservations,
            GST breakup, shipping, and coupon limits before locking your INR total.
          </Text>
          <ActionButton
            title="Validate & Lock Checkout Snapshot"
            loading={busy}
            disabled={!userId}
            onPress={() => void handleLockSnapshot()}
          />
        </Card>
      ) : (
        <>
          <Card>
            <View style={styles.rowBetween}>
              <Text style={styles.title}>{snapshot.checkout_number}</Text>
              <Badge label={snapshot.status} tone="primary" />
            </View>
            <Text style={styles.sub}>Expires: {snapshot.expires_at}</Text>
            <Text style={styles.line}>Subtotal: ₹{snapshot.subtotal_amount}</Text>
            <Text style={styles.line}>GST Breakup: ₹{snapshot.gst_amount}</Text>
            <Text style={styles.line}>Discount: -₹{snapshot.discount_amount}</Text>
            <Text style={styles.line}>Delivery: ₹{snapshot.delivery_charge}</Text>
            <Text style={styles.total}>
              Locked Payable Total: ₹{snapshot.total_amount}
            </Text>
          </Card>

          {snapshot.status === "AWAITING_CONFIRMATION" && (
            <Card>
              <Text style={styles.title}>Step 2: Select Native UPI Rail</Text>
              <View style={styles.row}>
                {(["UPI_INTENT", "UPI_COLLECT"] as const).map((m) => (
                  <Pressable
                    key={m}
                    onPress={() => setUpiMode(m)}
                    style={[
                      styles.modeChip,
                      upiMode === m && styles.modeChipActive,
                    ]}
                  >
                    <Text
                      style={[
                        styles.modeText,
                        upiMode === m && { color: "#FFFFFF" },
                      ]}
                    >
                      {m === "UPI_INTENT" ? "UPI Intent" : "UPI Collect"}
                    </Text>
                  </Pressable>
                ))}
              </View>

              {upiMode === "UPI_INTENT" ? (
                <View style={styles.row}>
                  {(["GPAY", "PHONEPE", "PAYTM", "BHIM", "ANY"] as const).map(
                    (app) => (
                      <Pressable
                        key={app}
                        onPress={() => setUpiApp(app)}
                        style={[
                          styles.appChip,
                          upiApp === app && styles.appChipActive,
                        ]}
                      >
                        <Text
                          style={[
                            styles.appText,
                            upiApp === app && { color: "#FFFFFF" },
                          ]}
                        >
                          {app}
                        </Text>
                      </Pressable>
                    )
                  )}
                </View>
              ) : (
                <TextInput
                  value={vpaInput}
                  onChangeText={setVpaInput}
                  autoCapitalize="none"
                  placeholder="Enter UPI ID (e.g. name@okhdfcbank)"
                  style={styles.input}
                />
              )}

              <View style={styles.confirmRow}>
                <Switch
                  value={explicitConfirm}
                  onValueChange={setExplicitConfirm}
                  trackColor={{ true: COLORS.primary, false: "#CBD5E1" }}
                />
                <Text style={styles.confirmLabel}>
                  I explicitly confirm this locked ₹{snapshot.total_amount} INR
                  order and authorize initiating a sandbox {upiMode} request.
                </Text>
              </View>

              <View style={styles.row}>
                <View style={{ flex: 2 }}>
                  <ActionButton
                    title={`Confirm & Pay ₹${snapshot.total_amount}`}
                    disabled={!explicitConfirm}
                    loading={busy}
                    onPress={() => void handlePayNow()}
                  />
                </View>
                <View style={{ flex: 1 }}>
                  <ActionButton
                    title="Cancel"
                    variant="outline"
                    disabled={busy}
                    onPress={() => void handleCancel()}
                  />
                </View>
              </View>
            </Card>
          )}
        </>
      )}

      {providersQuery.data && (
        <Card>
          <Text style={styles.title}>Backend Payment Provider Status</Text>
          {providersQuery.data.providers.map((p) => (
            <View key={p.provider_id} style={styles.provRow}>
              <Text style={styles.line}>{p.display_name}</Text>
              <Badge
                label={p.health_status}
                tone={p.health_status === "HEALTHY" ? "success" : "default"}
              />
            </View>
          ))}
        </Card>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  title: { fontSize: 15, fontWeight: "700", color: COLORS.text, marginBottom: 6 },
  sub: { fontSize: 12, color: COLORS.muted, marginBottom: 10 },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  line: { fontSize: 13, color: COLORS.text, marginBottom: 3 },
  total: { fontSize: 18, fontWeight: "800", color: COLORS.primaryDark, marginTop: 6 },
  row: { flexDirection: "row", gap: 8, flexWrap: "wrap", marginVertical: 8 },
  modeChip: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingVertical: 8,
    alignItems: "center",
  },
  modeChipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  modeText: { fontSize: 13, fontWeight: "700", color: COLORS.text },
  appChip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  appChipActive: { backgroundColor: COLORS.text, borderColor: COLORS.text },
  appText: { fontSize: 11, fontWeight: "600", color: COLORS.text },
  input: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 9,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
    marginBottom: 8,
  },
  confirmRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    marginVertical: 10,
  },
  confirmLabel: { flex: 1, fontSize: 12, color: COLORS.text, lineHeight: 17 },
  provRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingVertical: 4,
  },
});
