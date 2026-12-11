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
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  addCartItem,
  createWatchRule,
  fetchProductDetail,
  sendChatMessage,
} from "@/lib/commerce-api";
import type { ProductOfferVariant } from "@/types/api";

export default function ProductDetailAndComparisonScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const {
    userId,
    chatSessionId,
    language,
    comparisonIds,
    toggleCompareProduct,
  } = useSession();

  const [comparisonSummary, setComparisonSummary] = useState<string | null>(
    null
  );
  const [comparing, setComparing] = useState(false);

  const detailQuery = useQuery({
    queryKey: ["product-detail", id],
    queryFn: () => fetchProductDetail(String(id)),
    enabled: Boolean(id),
  });

  const handleAddOffer = async (offer: ProductOfferVariant) => {
    if (!userId) return;
    try {
      await addCartItem({
        user_id: userId,
        merchant_id: offer.merchant_id,
        product_variant_id: offer.variant_id,
        quantity: 1,
      });
      await qc.invalidateQueries({ queryKey: ["universal-cart"] });
      Alert.alert(
        "Added to Universal Cart",
        `${offer.variant_name} from ${offer.merchant_name} added.`,
        [
          { text: "Keep Shopping", style: "cancel" },
          { text: "View Cart", onPress: () => router.push("/(tabs)/cart") },
        ]
      );
    } catch (err) {
      Alert.alert(
        "Cart Error",
        err instanceof Error ? err.message : "Unable to add offer."
      );
    }
  };

  const handleRunComparison = async () => {
    if (!userId || !detailQuery.data) return;
    setComparing(true);
    try {
      const res = await sendChatMessage({
        user_id: userId,
        session_id: chatSessionId,
        message: `Compare ${detailQuery.data.name} with top similar products in ${detailQuery.data.category_name}`,
        language,
      });
      setComparisonSummary(res.message);
    } catch (err) {
      setComparisonSummary(
        err instanceof Error ? err.message : "Comparison unavailable."
      );
    } finally {
      setComparing(false);
    }
  };

  if (detailQuery.isLoading) {
    return <LoadingView label="Loading product offers..." />;
  }
  if (detailQuery.isError || !detailQuery.data) {
    return (
      <View style={styles.pad}>
        <ErrorView
          message={detailQuery.error?.message || "Product not found."}
          onRetry={() => void detailQuery.refetch()}
        />
      </View>
    );
  }

  const product = detailQuery.data;
  const inCompare = comparisonIds.includes(product.product_id);

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.pad}>
      <Card>
        <Badge label={product.category_name} tone="primary" />
        <Text style={styles.title}>{product.name}</Text>
        <Text style={styles.sub}>
          {product.brand} · ★ {product.average_rating} ({product.review_count}{" "}
          reviews) · GST {product.gst_rate_pct}%
        </Text>
        <Text style={styles.desc}>{product.description}</Text>
        <View style={styles.row}>
          <View style={{ flex: 1 }}>
            <ActionButton
              title={inCompare ? "Remove Compare" : "Add to Compare"}
              variant="outline"
              onPress={() => toggleCompareProduct(product.product_id)}
            />
          </View>
          <View style={{ flex: 1 }}>
            <ActionButton
              title="AI Compare"
              loading={comparing}
              onPress={() => void handleRunComparison()}
            />
          </View>
        </View>
      </Card>

      {comparisonSummary && (
        <Card style={{ backgroundColor: "#F0FDFA", borderColor: "#99F6E4" }}>
          <Text style={styles.sectionTitle}>Product Comparison Agent</Text>
          <Text style={styles.desc}>{comparisonSummary}</Text>
        </Card>
      )}

      {Object.keys(product.normalized_comparison_fields || {}).length > 0 && (
        <Card>
          <Text style={styles.sectionTitle}>Normalized Specifications</Text>
          {Object.entries(product.normalized_comparison_fields).map(
            ([k, v]) => (
              <View key={k} style={styles.specRow}>
                <Text style={styles.specKey}>{k}</Text>
                <Text style={styles.specVal}>{v}</Text>
              </View>
            )
          )}
        </Card>
      )}

      <Text style={styles.sectionTitle}>
        Multi-Merchant Offers ({product.offers.length})
      </Text>
      {product.offers.map((offer) => (
        <Card key={`${offer.variant_id}-${offer.merchant_id}`}>
          <View style={styles.offerTop}>
            <View style={{ flex: 1 }}>
              <Text style={styles.offerMerchant}>{offer.merchant_name}</Text>
              <Text style={styles.offerVar}>
                {offer.variant_name} · SKU {offer.sku}
              </Text>
            </View>
            <Badge label={offer.integration_type} />
          </View>
          <Text style={styles.offerPrice}>
            ₹{offer.selling_price}{" "}
            <Text style={styles.mrp}>MRP ₹{offer.mrp}</Text>
          </Text>
          <Text style={styles.stockText}>
            {offer.in_stock
              ? `In stock (${offer.available_quantity} available)`
              : "Currently out of stock"}
          </Text>
          <View style={styles.row}>
            <View style={{ flex: 1 }}>
              <ActionButton
                title="Add to Universal Cart"
                disabled={!offer.in_stock}
                onPress={() => void handleAddOffer(offer)}
              />
            </View>
            <View style={{ flex: 1 }}>
              <ActionButton
                title="Watch Price"
                variant="outline"
                onPress={async () => {
                  if (!userId) return;
                  try {
                    const target = Math.max(
                      1,
                      Math.floor(Number(offer.selling_price) * 0.9)
                    ).toFixed(2);
                    await createWatchRule({
                      user_id: userId,
                      product_id: product.product_id,
                      product_variant_id: offer.variant_id,
                      merchant_id: offer.merchant_id,
                      rule_type: offer.in_stock ? "PRICE_DROP" : "RESTOCK",
                      target_price: offer.in_stock ? target : null,
                    });
                    await qc.invalidateQueries({ queryKey: ["watch-rules"] });
                    Alert.alert(
                      "Watchlist Updated",
                      `Monitoring ${offer.merchant_name} for ₹${target}.`
                    );
                  } catch (err) {
                    Alert.alert(
                      "Watch Error",
                      err instanceof Error ? err.message : "Failed."
                    );
                  }
                }}
              />
            </View>
          </View>
        </Card>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  pad: { padding: 14, paddingBottom: 32 },
  title: { fontSize: 20, fontWeight: "800", color: COLORS.text, marginTop: 6 },
  sub: { fontSize: 12, color: COLORS.muted, marginTop: 4 },
  desc: { fontSize: 13, color: COLORS.text, lineHeight: 19, marginVertical: 10 },
  sectionTitle: {
    fontSize: 15,
    fontWeight: "700",
    color: COLORS.text,
    marginBottom: 8,
  },
  row: { flexDirection: "row", gap: 8, marginTop: 6 },
  offerTop: { flexDirection: "row", justifyContent: "space-between", gap: 8 },
  offerMerchant: { fontSize: 15, fontWeight: "700", color: COLORS.text },
  offerVar: { fontSize: 12, color: COLORS.muted },
  offerPrice: {
    fontSize: 18,
    fontWeight: "800",
    color: COLORS.text,
    marginTop: 8,
  },
  mrp: { fontSize: 12, fontWeight: "400", color: COLORS.muted },
  stockText: { fontSize: 12, color: COLORS.muted, marginVertical: 4 },
  specRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingVertical: 4,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  specKey: { fontSize: 12, color: COLORS.muted },
  specVal: { fontSize: 12, fontWeight: "600", color: COLORS.text },
});
