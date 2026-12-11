import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import {
  Alert,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  EmptyView,
  ErrorView,
  LoadingView,
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  deleteCartItem,
  optimizeCoupons,
  refreshCartPrices,
  updateCartQuantity,
  validateCheckout,
} from "@/lib/commerce-api";
import type { CouponOptimizationResult } from "@/types/api";

export default function UniversalCartScreen() {
  const router = useRouter();
  const qc = useQueryClient();
  const { userId } = useSession();

  const [couponInput, setCouponInput] = useState("");
  const [optResult, setOptResult] = useState<CouponOptimizationResult | null>(
    null
  );
  const [mutating, setMutating] = useState(false);

  const parsedCodes = couponInput
    .split(",")
    .map((c) => c.trim().toUpperCase())
    .filter(Boolean);

  const cartQuery = useQuery({
    queryKey: ["universal-cart", userId, parsedCodes.join(",")],
    queryFn: () =>
      validateCheckout({
        user_id: userId!,
        coupon_codes: parsedCodes,
        auto_optimize_coupons: true,
      }),
    enabled: Boolean(userId),
  });

  useFocusEffect(
    useCallback(() => {
      if (userId) {
        void cartQuery.refetch();
      }
    }, [userId, cartQuery.refetch])
  );

  const refresh = async () => {
    await qc.invalidateQueries({ queryKey: ["universal-cart"] });
  };

  const handleQty = async (itemId: string, nextQty: number) => {
    if (!userId || nextQty < 1) return;
    setMutating(true);
    try {
      await updateCartQuantity(itemId, {
        user_id: userId,
        quantity: nextQty,
        expected_cart_version: cartQuery.data?.cart_version,
      });
      await refresh();
    } catch (err) {
      Alert.alert(
        "Update Failed",
        err instanceof Error ? err.message : "Could not update quantity."
      );
    } finally {
      setMutating(false);
    }
  };

  const handleRemove = async (itemId: string) => {
    if (!userId) return;
    setMutating(true);
    try {
      await deleteCartItem(itemId, userId);
      await refresh();
    } catch (err) {
      Alert.alert(
        "Remove Failed",
        err instanceof Error ? err.message : "Could not remove item."
      );
    } finally {
      setMutating(false);
    }
  };

  const handleOptimize = async () => {
    if (!userId) return;
    setMutating(true);
    try {
      const res = await optimizeCoupons(userId, parsedCodes);
      setOptResult(res);
      await refresh();
    } catch (err) {
      Alert.alert(
        "Coupon Optimizer",
        err instanceof Error ? err.message : "Optimization failed."
      );
    } finally {
      setMutating(false);
    }
  };

  const handleRefreshPrices = async () => {
    if (!userId) return;
    setMutating(true);
    try {
      await refreshCartPrices(userId);
      await refresh();
    } finally {
      setMutating(false);
    }
  };

  if (!userId) {
    return (
      <EmptyView
        title="No Shopper Selected"
        subtitle="Select a shopper on the Welcome screen first."
      />
    );
  }

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      {cartQuery.isLoading ? (
        <LoadingView label="Validating universal multi-merchant cart..." />
      ) : cartQuery.isError ? (
        <ErrorView
          message={cartQuery.error.message}
          onRetry={() => void cartQuery.refetch()}
        />
      ) : !cartQuery.data?.merchant_groups.length ? (
        <View style={{ gap: 12 }}>
          <EmptyView
            title="Your Universal Cart is empty"
            subtitle="Add items from one or more merchants in Discover or Assistant Chat."
          />
          <ActionButton
            title="Browse Products"
            onPress={() => router.push("/(tabs)/discover")}
          />
        </View>
      ) : (
        <>
          {cartQuery.data.price_changes_detected && (
            <Card style={{ backgroundColor: COLORS.amberBg, borderColor: COLORS.amberBorder }}>
              <Text style={styles.warnTitle}>
                Live merchant prices changed since you added items
              </Text>
              <ActionButton
                title="Acknowledge & Refresh Prices"
                variant="outline"
                loading={mutating}
                onPress={() => void handleRefreshPrices()}
              />
            </Card>
          )}

          {cartQuery.data.errors.length > 0 && (
            <ErrorView
              message={cartQuery.data.errors.map((e) => e.message).join(" | ")}
              onRetry={() => void cartQuery.refetch()}
            />
          )}

          <Text style={styles.heading}>
            Merchant Fulfillment Groups ({cartQuery.data.merchant_groups.length})
          </Text>

          {cartQuery.data.merchant_groups.map((grp) => (
            <Card key={grp.merchant_id}>
              <View style={styles.rowBetween}>
                <Text style={styles.merchantName}>{grp.merchant_name}</Text>
                <Badge label={grp.integration_type} tone="primary" />
              </View>
              <Text style={styles.eta}>{grp.estimated_delivery_days}</Text>

              {grp.items.map((item) => (
                <View key={item.cart_item_id} style={styles.itemBox}>
                  <Text style={styles.itemName}>{item.product_name}</Text>
                  <Text style={styles.itemSub}>
                    {item.variant_name} · ₹{item.live_unit_price_inr} · GST{" "}
                    {item.gst_rate_pct}% · Stock {item.available_stock}
                  </Text>
                  <View style={styles.qtyRow}>
                    <ActionButton
                      title="−"
                      variant="outline"
                      disabled={mutating || item.quantity <= 1}
                      onPress={() =>
                        void handleQty(item.cart_item_id, item.quantity - 1)
                      }
                    />
                    <Text style={styles.qtyText}>Qty {item.quantity}</Text>
                    <ActionButton
                      title="+"
                      variant="outline"
                      disabled={mutating || item.quantity >= item.available_stock}
                      onPress={() =>
                        void handleQty(item.cart_item_id, item.quantity + 1)
                      }
                    />
                    <ActionButton
                      title="Remove"
                      variant="danger"
                      disabled={mutating}
                      onPress={() => void handleRemove(item.cart_item_id)}
                    />
                  </View>
                </View>
              ))}

              <Text style={styles.merchantTotals}>
                Subtotal ₹{grp.subtotal_inr} · GST ₹{grp.gst_amount_inr} ·
                Shipping ₹{grp.delivery_charge_inr} · Group Total ₹
                {grp.merchant_payable_inr}
              </Text>
            </Card>
          ))}

          <Card>
            <Text style={styles.heading}>Coupon & Offer Optimizer</Text>
            <TextInput
              value={couponInput}
              onChangeText={setCouponInput}
              placeholder="Optional coupon codes (comma-separated)"
              autoCapitalize="characters"
              style={styles.input}
            />
            <ActionButton
              title="Find Best Coupon Combination"
              variant="outline"
              loading={mutating}
              onPress={() => void handleOptimize()}
            />
            {(optResult || cartQuery.data.coupon_optimization) && (
              <View style={{ marginTop: 8 }}>
                <Text style={styles.savings}>
                  Best Savings: ₹
                  {(optResult ?? cartQuery.data.coupon_optimization)!
                    .total_savings_inr}{" "}
                  (
                  {(optResult ?? cartQuery.data.coupon_optimization)!
                    .combinations_evaluated}{" "}
                  combinations evaluated)
                </Text>
              </View>
            )}
          </Card>

          <Card>
            <Text style={styles.heading}>Deterministic INR Ledger Totals</Text>
            <Text style={styles.ledgerRow}>
              Subtotal: ₹{cartQuery.data.totals.subtotal_inr}
            </Text>
            <Text style={styles.ledgerRow}>
              GST Included: ₹{cartQuery.data.totals.gst_amount_inr}
            </Text>
            <Text style={styles.ledgerRow}>
              Discount: -₹{cartQuery.data.totals.discount_inr}
            </Text>
            <Text style={styles.ledgerRow}>
              Delivery: ₹{cartQuery.data.totals.delivery_charge_inr}
            </Text>
            <Text style={styles.grandTotal}>
              Payable Total: ₹{cartQuery.data.totals.payable_total_inr}
            </Text>
            <View style={{ marginTop: 12 }}>
              <ActionButton
                title="Proceed to Deterministic Checkout"
                disabled={!cartQuery.data.valid}
                onPress={() =>
                  router.push({
                    pathname: "/checkout",
                    params: { coupons: parsedCodes.join(",") },
                  })
                }
              />
            </View>
          </Card>
        </>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  heading: { fontSize: 15, fontWeight: "700", color: COLORS.text, marginBottom: 8 },
  warnTitle: { fontSize: 13, fontWeight: "700", color: COLORS.amberText, marginBottom: 8 },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  merchantName: { fontSize: 15, fontWeight: "700", color: COLORS.text },
  eta: { fontSize: 11, color: COLORS.muted, marginTop: 2, marginBottom: 8 },
  itemBox: {
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
    paddingTop: 8,
    marginTop: 8,
  },
  itemName: { fontSize: 13, fontWeight: "700", color: COLORS.text },
  itemSub: { fontSize: 11, color: COLORS.muted, marginVertical: 4 },
  qtyRow: { flexDirection: "row", alignItems: "center", gap: 8, marginTop: 4 },
  qtyText: { fontSize: 13, fontWeight: "700", color: COLORS.text },
  merchantTotals: {
    fontSize: 12,
    fontWeight: "600",
    color: COLORS.text,
    marginTop: 10,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
    paddingTop: 8,
  },
  input: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
    marginBottom: 8,
  },
  savings: { fontSize: 12, fontWeight: "700", color: COLORS.success },
  ledgerRow: { fontSize: 13, color: COLORS.text, marginBottom: 3 },
  grandTotal: { fontSize: 18, fontWeight: "800", color: COLORS.primaryDark, marginTop: 6 },
});
