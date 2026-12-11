import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import React, { useState } from "react";
import {
  Alert,
  Pressable,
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
  addCartItem,
  createWatchRule,
  fetchCategories,
  searchCatalog,
  sendChatMessage,
} from "@/lib/commerce-api";
import type { CatalogProductItem } from "@/types/api";

export default function ProductDiscoveryScreen() {
  const router = useRouter();
  const qc = useQueryClient();
  const { userId, chatSessionId, language, comparisonIds, toggleCompareProduct } =
    useSession();

  const [queryText, setQueryText] = useState("");
  const [compareSummary, setCompareSummary] = useState<string | null>(null);
  const [comparing, setComparing] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState<string | undefined>(
    undefined
  );
  const [sortBy, setSortBy] = useState<
    "relevance" | "price_asc" | "price_desc" | "rating"
  >("relevance");

  const categoriesQuery = useQuery({
    queryKey: ["catalog-categories"],
    queryFn: fetchCategories,
  });

  const searchQuery = useQuery({
    queryKey: ["catalog-search", queryText, selectedCategory, sortBy],
    queryFn: () =>
      searchCatalog({
        q: queryText || undefined,
        category: selectedCategory,
        sort_by: sortBy,
        limit: 20,
      }),
  });

  const handleAdd = async (item: CatalogProductItem) => {
    if (!userId || !item.merchant_id || !item.variant_id) {
      router.push(`/product/${item.product_id}`);
      return;
    }
    try {
      await addCartItem({
        user_id: userId,
        merchant_id: item.merchant_id,
        product_variant_id: item.variant_id,
        quantity: 1,
      });
      await qc.invalidateQueries({ queryKey: ["universal-cart"] });
      Alert.alert(
        "Added to Universal Cart",
        `${item.name} (${item.merchant_name ?? "Merchant"}) added.`
      );
    } catch (err) {
      Alert.alert(
        "Could Not Add",
        err instanceof Error ? err.message : "Failed to add item."
      );
    }
  };

  const handleWatch = async (item: CatalogProductItem) => {
    if (!userId) return;
    try {
      const target = Math.max(
        1,
        Math.floor(Number(item.selling_price) * 0.9)
      ).toFixed(2);
      await createWatchRule({
        user_id: userId,
        product_id: item.product_id,
        product_variant_id: item.variant_id,
        rule_type: item.in_stock ? "PRICE_DROP" : "RESTOCK",
        target_price: item.in_stock ? target : null,
      });
      await qc.invalidateQueries({ queryKey: ["watch-rules"] });
      Alert.alert(
        "Watch Alert Created",
        item.in_stock
          ? `Alert active when ${item.name} drops to ₹${target}.`
          : `Restock alert active for ${item.name}.`
      );
    } catch (err) {
      Alert.alert(
        "Watch Alert Error",
        err instanceof Error ? err.message : "Failed to create alert."
      );
    }
  };

  return (
    <ScrollView
      style={styles.root}
      contentContainerStyle={styles.container}
    >
      <TextInput
        value={queryText}
        onChangeText={setQueryText}
        placeholder="Search shoes, audio, apparel, appliances..."
        style={styles.searchInput}
      />

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        style={{ marginBottom: 8 }}
      >
        <View style={styles.chipRow}>
          <Pressable
            onPress={() => setSelectedCategory(undefined)}
            style={[styles.chip, !selectedCategory && styles.chipActive]}
          >
            <Text
              style={[
                styles.chipText,
                !selectedCategory && { color: "#FFFFFF" },
              ]}
            >
              All
            </Text>
          </Pressable>
          {categoriesQuery.data?.map((c) => (
            <Pressable
              key={c.id}
              onPress={() => setSelectedCategory(c.name)}
              style={[
                styles.chip,
                selectedCategory === c.name && styles.chipActive,
              ]}
            >
              <Text
                style={[
                  styles.chipText,
                  selectedCategory === c.name && { color: "#FFFFFF" },
                ]}
              >
                {c.name}
              </Text>
            </Pressable>
          ))}
        </View>
      </ScrollView>

      <View style={styles.sortRow}>
        {(
          [
            ["relevance", "Relevance"],
            ["price_asc", "Price ↑"],
            ["price_desc", "Price ↓"],
            ["rating", "Rating"],
          ] as const
        ).map(([key, label]) => (
          <Pressable
            key={key}
            onPress={() => setSortBy(key)}
            style={[styles.sortPill, sortBy === key && styles.sortPillActive]}
          >
            <Text
              style={[styles.sortText, sortBy === key && { color: "#FFFFFF" }]}
            >
              {label}
            </Text>
          </Pressable>
        ))}
      </View>

      {searchQuery.data?.search_metadata?.fallback_reason && (
        <Text style={styles.disclosure}>
          Search Mode: {searchQuery.data.search_metadata.search_mode ?? "hybrid"} —{" "}
          {searchQuery.data.search_metadata.fallback_reason}
        </Text>
      )}

      {comparisonIds.length > 0 && (
        <Card style={{ backgroundColor: "#F0FDFA", borderColor: "#99F6E4" }}>
          <View style={styles.topRow}>
            <Text style={styles.name}>
              Compare Selection ({comparisonIds.length})
            </Text>
            <ActionButton
              title={
                comparisonIds.length >= 2
                  ? "Run AI Comparison"
                  : "Select 1 More Product"
              }
              disabled={comparisonIds.length < 2 || !userId}
              loading={comparing}
              onPress={async () => {
                if (!userId || comparisonIds.length < 2) return;
                setComparing(true);
                try {
                  const selectedNames = (searchQuery.data?.items ?? [])
                    .filter((it) => comparisonIds.includes(it.product_id))
                    .map((it) => it.name);
                  const prompt =
                    selectedNames.length >= 2
                      ? `Compare ${selectedNames.slice(0, 3).join(" vs ")}`
                      : `Compare products ${comparisonIds.slice(0, 3).join(", ")}`;
                  const res = await sendChatMessage({
                    user_id: userId,
                    session_id: chatSessionId,
                    message: prompt,
                    language,
                  });
                  setCompareSummary(res.message);
                } catch (err) {
                  Alert.alert(
                    "Comparison Failed",
                    err instanceof Error ? err.message : "Could not compare."
                  );
                } finally {
                  setComparing(false);
                }
              }}
            />
          </View>
          {compareSummary && (
            <Text style={[styles.meta, { color: COLORS.text, marginTop: 8 }]}>
              {compareSummary}
            </Text>
          )}
        </Card>
      )}

      {searchQuery.isLoading ? (
        <LoadingView label="Searching hybrid catalog..." />
      ) : searchQuery.isError ? (
        <ErrorView
          message={searchQuery.error.message}
          onRetry={() => void searchQuery.refetch()}
        />
      ) : !searchQuery.data?.items.length ? (
        <EmptyView
          title="No matching products"
          subtitle="Try clearing filters or searching another product keyword."
        />
      ) : (
        searchQuery.data.items.map((item) => {
          const inCompare = comparisonIds.includes(item.product_id);
          return (
            <Card key={item.product_id}>
              <View style={styles.topRow}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.name}>{item.name}</Text>
                  <Text style={styles.meta}>
                    {item.brand} · {item.category} · ★ {item.average_rating}
                  </Text>
                </View>
                <Badge
                  label={item.in_stock ? "In Stock" : "Out of Stock"}
                  tone={item.in_stock ? "success" : "danger"}
                />
              </View>
              <Text style={styles.price}>
                ₹{item.selling_price}{" "}
                <Text style={styles.merchantSub}>
                  via {item.merchant_name ?? "Verified Seller"}
                </Text>
              </Text>
              <View style={styles.btnRow}>
                <View style={{ flex: 1 }}>
                  <ActionButton
                    title="Details"
                    variant="outline"
                    onPress={() => router.push(`/product/${item.product_id}`)}
                  />
                </View>
                <View style={{ flex: 1 }}>
                  <ActionButton
                    title="Add to Cart"
                    disabled={!item.in_stock}
                    onPress={() => void handleAdd(item)}
                  />
                </View>
              </View>
              <View style={[styles.btnRow, { marginTop: 6 }]}>
                <Pressable
                  onPress={() => toggleCompareProduct(item.product_id)}
                  style={styles.miniBtn}
                >
                  <Text style={styles.miniBtnText}>
                    {inCompare ? "✓ In Compare" : "+ Compare"}
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => void handleWatch(item)}
                  style={styles.miniBtn}
                >
                  <Text style={styles.miniBtnText}>🔔 Watch Price/Stock</Text>
                </Pressable>
              </View>
            </Card>
          );
        })
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  searchInput: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    backgroundColor: "#FFFFFF",
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    marginBottom: 10,
  },
  chipRow: { flexDirection: "row", gap: 6 },
  chip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 18,
    paddingHorizontal: 12,
    paddingVertical: 6,
    backgroundColor: "#FFFFFF",
  },
  chipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  chipText: { fontSize: 12, fontWeight: "600", color: COLORS.text },
  sortRow: { flexDirection: "row", gap: 6, marginBottom: 10, flexWrap: "wrap" },
  sortPill: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 5,
    backgroundColor: "#FFFFFF",
  },
  sortPillActive: { backgroundColor: COLORS.text, borderColor: COLORS.text },
  sortText: { fontSize: 11, fontWeight: "600", color: COLORS.text },
  disclosure: { fontSize: 11, color: COLORS.muted, marginBottom: 10 },
  topRow: { flexDirection: "row", justifyContent: "space-between", gap: 8 },
  name: { fontSize: 15, fontWeight: "700", color: COLORS.text },
  meta: { fontSize: 12, color: COLORS.muted, marginTop: 2 },
  price: { fontSize: 17, fontWeight: "800", color: COLORS.text, marginVertical: 8 },
  merchantSub: { fontSize: 12, fontWeight: "400", color: COLORS.muted },
  btnRow: { flexDirection: "row", gap: 8 },
  miniBtn: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingVertical: 6,
    alignItems: "center",
    backgroundColor: "#F8FAFC",
  },
  miniBtnText: { fontSize: 11, fontWeight: "600", color: COLORS.text },
});
