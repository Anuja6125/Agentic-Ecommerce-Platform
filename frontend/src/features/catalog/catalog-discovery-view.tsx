"use client";

import {
  AlertCircle,
  Bell,
  CheckCircle2,
  Eye,
  Filter,
  Loader2,
  Package,
  Search,
  ShoppingCart,
  Sparkles,
  Star,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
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
import {
  fetchCatalogCategories,
  fetchCatalogProductDetail,
  searchCatalogProducts,
} from "@/features/catalog/api";
import {
  addProductToCart,
  fetchDemoUsers,
  fetchUserCart,
} from "@/features/commerce/api";
import { createWatchRule } from "@/features/watchlist/api";
import { ensureDemoLogin } from "@/lib/auth";
import { useSessionStore } from "@/stores/session-store";
import type {
  CartSummary,
  CatalogCategoryItem,
  CatalogSearchItem,
  CatalogSearchResponse,
  DemoUserSummary,
  ProductIntelligenceDetail,
} from "@/types/api";

type SortMode =
  | "relevance"
  | "price_asc"
  | "price_desc"
  | "rating"
  | "popularity";

export function CatalogDiscoveryView() {
  const router = useRouter();
  const setPendingAiPrompt = useSessionStore((s) => s.setPendingAiPrompt);

  const [users, setUsers] = useState<DemoUserSummary[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string>("");
  const [cart, setCart] = useState<CartSummary | null>(null);
  const [categories, setCategories] = useState<CatalogCategoryItem[]>([]);

  const [queryInput, setQueryInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [category, setCategory] = useState("");
  const [brand, setBrand] = useState("");
  const [merchantId, setMerchantId] = useState("");
  const [size, setSize] = useState("");
  const [minPrice, setMinPrice] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [minRating, setMinRating] = useState("");
  const [inStockOnly, setInStockOnly] = useState(false);
  const [sortBy, setSortBy] = useState<SortMode>("relevance");

  const [searchResult, setSearchResult] =
    useState<CatalogSearchResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [addingKey, setAddingKey] = useState<string | null>(null);
  const [cartNotice, setCartNotice] = useState<string | null>(null);

  const [detailProduct, setDetailProduct] =
    useState<ProductIntelligenceDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([fetchDemoUsers(), fetchCatalogCategories()])
      .then(([fetchedUsers, fetchedCats]) => {
        if (!active) return;
        setUsers(fetchedUsers);
        const firstUser = fetchedUsers[0];
        if (firstUser) {
          setSelectedUserId(firstUser.id);
        }
        setCategories(fetchedCats);
      })
      .catch((err) => {
        if (!active) return;
        setErrorMessage(
          err instanceof Error
            ? `Failed to initialize catalog data: ${err.message}`
            : "Failed to initialize catalog data."
        );
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!selectedUserId) return;
    let active = true;
    void ensureDemoLogin(selectedUserId).then(() => {
      if (!active) return;
      fetchUserCart(selectedUserId)
        .then((c) => {
          if (active) setCart(c);
        })
        .catch(() => {
          if (active) setCart(null);
        });
    });
    return () => {
      active = false;
    };
  }, [selectedUserId]);

  const executeSearch = useCallback(async () => {
    setIsLoading(true);
    setErrorMessage(null);
    try {
      const result = await searchCatalogProducts({
        q: activeQuery || undefined,
        category: category || undefined,
        brand: brand || undefined,
        merchant_id: merchantId || undefined,
        size: size || undefined,
        min_price: minPrice || undefined,
        max_price: maxPrice || undefined,
        min_rating: minRating || undefined,
        in_stock: inStockOnly || undefined,
        sort_by: sortBy,
        limit: 30,
      });
      setSearchResult(result);
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? `Search failed: ${err.message}`
          : "Catalog search failed."
      );
    } finally {
      setIsLoading(false);
    }
  }, [
    activeQuery,
    category,
    brand,
    merchantId,
    size,
    minPrice,
    maxPrice,
    minRating,
    inStockOnly,
    sortBy,
  ]);

  useEffect(() => {
    void executeSearch();
  }, [executeSearch]);

  async function handleAddToCart(
    merchant: string,
    variantId: string,
    label: string
  ) {
    if (!selectedUserId) {
      setErrorMessage("Please wait for shopper session to initialize.");
      return;
    }
    const key = `${variantId}-${merchant}`;
    setAddingKey(key);
    setCartNotice(null);
    setErrorMessage(null);
    try {
      const updated = await addProductToCart({
        user_id: selectedUserId,
        merchant_id: merchant,
        product_variant_id: variantId,
        quantity: 1,
      });
      setCart(updated);
      setCartNotice(`Added "${label}" to your universal cart.`);
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? `Failed to add item to cart: ${err.message}`
          : "Failed to add item to cart."
      );
    } finally {
      setAddingKey(null);
    }
  }

  async function handleOpenDetail(productId: string) {
    setDetailLoading(true);
    setErrorMessage(null);
    try {
      const detail = await fetchCatalogProductDetail(productId);
      setDetailProduct(detail);
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? `Failed to load product details: ${err.message}`
          : "Failed to load product details."
      );
    } finally {
      setDetailLoading(false);
    }
  }

  function handleAskAi(item: CatalogSearchItem | ProductIntelligenceDetail) {
    const prompt = `Compare ${item.name} with similar ${item.brand} options and check the best price`;
    setPendingAiPrompt(prompt);
    router.push("/");
  }

  async function handleQuickWatch(params: {
    productId: string;
    variantId: string;
    merchantId?: string | null;
    name: string;
    sellingPrice: string;
    inStock: boolean;
  }) {
    if (!selectedUserId) return;
    setCartNotice(null);
    setErrorMessage(null);
    try {
      const ruleType = params.inStock ? "PRICE_DROP" : "RESTOCK";
      const targetPrice = params.inStock
        ? Math.max(1, Math.round(Number(params.sellingPrice) * 0.95)).toFixed(2)
        : null;
      await createWatchRule({
        user_id: selectedUserId,
        product_id: params.productId,
        product_variant_id: params.variantId,
        merchant_id: params.merchantId ?? null,
        rule_type: ruleType,
        target_price: targetPrice,
        notification_channels: ["IN_APP"],
      });
      setCartNotice(
        ruleType === "PRICE_DROP"
          ? `Price-drop alert set for "${params.name}" at ≤ ₹${targetPrice} (manage in Watchlist).`
          : `Restock alert set for "${params.name}" (manage in Watchlist).`
      );
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? `Could not create watch rule: ${err.message}`
          : "Could not create watch rule."
      );
    }
  }

  function handleResetFilters() {
    setQueryInput("");
    setActiveQuery("");
    setCategory("");
    setBrand("");
    setMerchantId("");
    setSize("");
    setMinPrice("");
    setMaxPrice("");
    setMinRating("");
    setInStockOnly(false);
    setSortBy("relevance");
  }

  const meta = searchResult?.search_metadata;

  return (
    <div className="space-y-6">
      {/* Header & Search Bar */}
      <Card>
        <CardHeader className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2 text-xl">
                <Search className="h-5 w-5 text-primary" />
                Hybrid Product Catalog & Discovery Engine
              </CardTitle>
              <CardDescription>
                PostgreSQL Full-Text Search (GIN) + pgvector cosine retrieval +
                Weighted Reciprocal Rank Fusion across verified Indian sellers.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {users.length > 0 && (
                <select
                  aria-label="Shopper account"
                  value={selectedUserId}
                  onChange={(e) => setSelectedUserId(e.target.value)}
                  className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
                >
                  {users.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.full_name}
                    </option>
                  ))}
                </select>
              )}
              <Badge variant="outline" className="gap-1.5 py-1">
                <ShoppingCart className="h-3.5 w-3.5" />
                Cart:{" "}
                {cart
                  ? `${cart.items.length} item(s) · ₹${cart.total_amount}`
                  : "0 items"}
              </Badge>
              <Link
                href="/checkout"
                className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground transition hover:bg-primary/90"
              >
                Checkout →
              </Link>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              setActiveQuery(queryInput);
            }}
            className="flex flex-col gap-2 sm:flex-row"
          >
            <input
              type="text"
              aria-label="Search catalog products"
              placeholder="Search e.g. 'running shoes', 'Sony ANC headphones', 'tri-ply cooker', 'niacinamide serum'..."
              value={queryInput}
              onChange={(e) => setQueryInput(e.target.value)}
              className="flex-1 rounded-md border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
            />
            <div className="flex gap-2">
              <Button type="submit" disabled={isLoading}>
                {isLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Search className="h-4 w-4" />
                )}
                Search
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={handleResetFilters}
              >
                Reset
              </Button>
            </div>
          </form>

          {/* Transparent Engine & Fallback Status Strip */}
          {meta && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
              <Badge variant="secondary">Engine: {meta.ranking_strategy}</Badge>
              <Badge variant="outline">Semantic: {meta.semantic_mode}</Badge>
              <Badge variant="outline">Typesense: {meta.typesense_status}</Badge>
              <span>{meta.latency_ms} ms</span>
              {meta.fallback_notice && (
                <span className="text-amber-700">{meta.fallback_notice}</span>
              )}
            </div>
          )}
        </CardHeader>
      </Card>

      {/* Alerts */}
      {errorMessage && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      {cartNotice && (
        <div className="flex items-center justify-between gap-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-800">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4" />
            {cartNotice}
          </span>
          <div className="flex items-center gap-3">
            <Link
              href="/checkout"
              className="font-medium text-emerald-900 underline hover:text-emerald-700"
            >
              Go to Checkout →
            </Link>
            <button
              type="button"
              onClick={() => setCartNotice(null)}
              className="text-emerald-700 hover:underline"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[260px_1fr]">
        {/* Filters Sidebar */}
        <Card className="h-fit">
          <CardHeader className="pb-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Filter className="h-4 w-4" />
              Filters & Sort
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">
                Sort By
              </label>
              <select
                aria-label="Sort products"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortMode)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              >
                <option value="relevance">Hybrid Relevance (RRF)</option>
                <option value="price_asc">Price: Low to High (INR)</option>
                <option value="price_desc">Price: High to Low (INR)</option>
                <option value="rating">Customer Rating</option>
                <option value="popularity">Popularity (Reviews)</option>
              </select>
            </div>

            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">
                Category
              </label>
              <select
                aria-label="Filter by category"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              >
                <option value="">All Categories</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.slug}>
                    {c.name} ({c.product_count})
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">Brand</label>
              <select
                aria-label="Filter by brand"
                value={brand}
                onChange={(e) => setBrand(e.target.value)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              >
                <option value="">All Brands</option>
                {(searchResult?.facets.brands ?? []).map((b) => (
                  <option key={b.name} value={b.name}>
                    {b.name} ({b.count})
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">
                Merchant
              </label>
              <select
                aria-label="Filter by merchant"
                value={merchantId}
                onChange={(e) => setMerchantId(e.target.value)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              >
                <option value="">All Merchants</option>
                {(searchResult?.facets.merchants ?? []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name} ({m.count})
                  </option>
                ))}
              </select>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <label className="font-medium text-muted-foreground">
                  Min ₹
                </label>
                <input
                  type="number"
                  min="0"
                  placeholder="0"
                  value={minPrice}
                  onChange={(e) => setMinPrice(e.target.value)}
                  className="w-full rounded-md border bg-background px-2 py-1.5"
                />
              </div>
              <div className="space-y-1">
                <label className="font-medium text-muted-foreground">
                  Max ₹
                </label>
                <input
                  type="number"
                  min="0"
                  placeholder="30000"
                  value={maxPrice}
                  onChange={(e) => setMaxPrice(e.target.value)}
                  className="w-full rounded-md border bg-background px-2 py-1.5"
                />
              </div>
            </div>

            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">
                Size / Variant
              </label>
              <input
                type="text"
                placeholder="e.g. UK 9, L, 500ml"
                value={size}
                onChange={(e) => setSize(e.target.value)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              />
            </div>

            <div className="space-y-1">
              <label className="font-medium text-muted-foreground">
                Minimum Rating
              </label>
              <select
                aria-label="Filter by rating"
                value={minRating}
                onChange={(e) => setMinRating(e.target.value)}
                className="w-full rounded-md border bg-background px-2.5 py-1.5"
              >
                <option value="">Any Rating</option>
                <option value="4.5">4.5★ & above</option>
                <option value="4.0">4.0★ & above</option>
                <option value="3.5">3.5★ & above</option>
              </select>
            </div>

            <label className="flex items-center gap-2 pt-1">
              <input
                type="checkbox"
                checked={inStockOnly}
                onChange={(e) => setInStockOnly(e.target.checked)}
                className="rounded border"
              />
              <span>In-stock offers only</span>
            </label>
          </CardContent>
        </Card>

        {/* Results Grid */}
        <div className="space-y-4">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>
              Showing{" "}
              <strong className="text-foreground">
                {searchResult?.items.length ?? 0}
              </strong>{" "}
              of{" "}
              <strong className="text-foreground">
                {searchResult?.total ?? 0}
              </strong>{" "}
              products
            </span>
          </div>

          {isLoading ? (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {[1, 2, 3, 4, 5, 6].map((idx) => (
                <div
                  key={idx}
                  className="h-64 animate-pulse rounded-lg border bg-muted/40 p-4"
                />
              ))}
            </div>
          ) : searchResult && searchResult.items.length === 0 ? (
            <Card className="border-dashed">
              <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
                <Package className="h-10 w-10 text-muted-foreground" />
                <p className="text-sm font-medium">
                  No products matched your filters.
                </p>
                <p className="text-xs text-muted-foreground">
                  Try clearing price bounds, size, or switching categories.
                </p>
                <Button variant="outline" size="sm" onClick={handleResetFilters}>
                  Clear All Filters
                </Button>
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {(searchResult?.items ?? []).map((item) => {
                const addKey = `${item.variant_id}-${item.merchant_id}`;
                return (
                  <Card
                    key={item.product_id}
                    className="flex flex-col justify-between transition hover:shadow-md"
                  >
                    <CardHeader className="space-y-2 pb-2">
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant="secondary" className="text-[10px]">
                          {item.brand}
                        </Badge>
                        <span className="flex items-center gap-0.5 text-xs font-medium text-amber-600">
                          <Star className="h-3.5 w-3.5 fill-current" />
                          {item.average_rating} ({item.review_count})
                        </span>
                      </div>
                      <CardTitle className="line-clamp-2 text-sm leading-snug">
                        {item.name}
                      </CardTitle>
                      <p className="text-[11px] text-muted-foreground">
                        {item.category} · {item.variant_name}
                      </p>
                    </CardHeader>

                    <CardContent className="space-y-3 pt-0">
                      <div>
                        <div className="flex items-baseline gap-2">
                          <span className="text-lg font-bold">
                            ₹{item.selling_price}
                          </span>
                          <span className="text-xs text-muted-foreground line-through">
                            ₹{item.mrp}
                          </span>
                          <span className="text-xs font-medium text-emerald-600">
                            {item.discount_pct}% off
                          </span>
                        </div>
                        <p className="mt-0.5 text-[11px] text-muted-foreground">
                          Best offer: {item.merchant_name}
                          {item.merchant_offer_count > 1 &&
                            ` (+${item.merchant_offer_count - 1} more seller${
                              item.merchant_offer_count > 2 ? "s" : ""
                            })`}
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          {item.in_stock
                            ? `${item.available_quantity} in stock`
                            : "Out of stock"}
                        </p>
                      </div>

                      {item.relevance_signals.explanation && (
                        <p className="rounded bg-muted/60 px-2 py-1 text-[10px] text-muted-foreground">
                          {item.relevance_signals.explanation}
                        </p>
                      )}

                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          className="flex-1"
                          disabled={
                            !item.in_stock || addingKey === addKey || !selectedUserId
                          }
                          onClick={() =>
                            void handleAddToCart(
                              item.merchant_id,
                              item.variant_id,
                              item.name
                            )
                          }
                        >
                          {addingKey === addKey ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <ShoppingCart className="h-3.5 w-3.5" />
                          )}
                          Add
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => void handleOpenDetail(item.product_id)}
                        >
                          <Eye className="h-3.5 w-3.5" />
                          Details
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          title={
                            item.in_stock
                              ? "Watch price drop (5% below live price)"
                              : "Watch for restock"
                          }
                          disabled={!selectedUserId}
                          onClick={() =>
                            void handleQuickWatch({
                              productId: item.product_id,
                              variantId: item.variant_id,
                              merchantId: item.merchant_id,
                              name: item.name,
                              sellingPrice: item.selling_price,
                              inStock: item.in_stock,
                            })
                          }
                        >
                          <Bell className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          title="Compare or ask AI assistant"
                          onClick={() => handleAskAi(item)}
                        >
                          <Sparkles className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Product Detail Intelligence Modal */}
      {(detailProduct || detailLoading) && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <div className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-xl border bg-background p-6 shadow-xl">
            {detailLoading || !detailProduct ? (
              <div className="flex items-center justify-center py-12">
                <Loader2 className="h-6 w-6 animate-spin" />
              </div>
            ) : (
              <div className="space-y-5">
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <Badge variant="secondary">{detailProduct.brand}</Badge>
                      <Badge variant="outline">
                        {detailProduct.category_name}
                      </Badge>
                      <span className="flex items-center gap-1 text-xs font-medium text-amber-600">
                        <Star className="h-3.5 w-3.5 fill-current" />
                        {detailProduct.average_rating} ({detailProduct.review_count}{" "}
                        reviews)
                      </span>
                    </div>
                    <h2 className="mt-2 text-lg font-bold">
                      {detailProduct.name}
                    </h2>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {detailProduct.description}
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setDetailProduct(null)}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </div>

                {/* Normalized Comparison Specifications */}
                <div className="rounded-lg border bg-muted/20 p-3">
                  <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Normalized Specifications
                  </h3>
                  <div className="grid gap-2 text-xs sm:grid-cols-2">
                    {Object.entries(
                      detailProduct.normalized_comparison_fields
                    ).map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-2 border-b pb-1">
                        <span className="text-muted-foreground">{k}</span>
                        <span className="font-medium">{v}</span>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Multi-Merchant Offers Table */}
                <div className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Merchant Offers ({detailProduct.offers.length})
                  </h3>
                  <div className="space-y-2">
                    {detailProduct.offers.map((offer) => {
                      const key = `${offer.variant_id}-${offer.merchant_id}`;
                      return (
                        <div
                          key={key}
                          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-xs"
                        >
                          <div>
                            <p className="font-semibold">
                              {offer.merchant_name}{" "}
                              <Badge variant="outline" className="ml-1 text-[10px]">
                                {offer.integration_type}
                              </Badge>
                            </p>
                            <p className="text-muted-foreground">
                              {offer.variant_name} · SKU {offer.sku} ·{" "}
                              {offer.available_quantity} in stock
                            </p>
                          </div>
                          <div className="flex items-center gap-3">
                            <div className="text-right">
                              <p className="text-sm font-bold">
                                ₹{offer.selling_price}
                              </p>
                              <p className="text-[11px] text-muted-foreground line-through">
                                ₹{offer.mrp}
                              </p>
                            </div>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              disabled={!selectedUserId}
                              onClick={() =>
                                void handleQuickWatch({
                                  productId: detailProduct.product_id,
                                  variantId: offer.variant_id,
                                  merchantId: offer.merchant_id,
                                  name: `${detailProduct.name} (${offer.variant_name})`,
                                  sellingPrice: offer.selling_price,
                                  inStock: offer.in_stock,
                                })
                              }
                            >
                              <Bell className="h-3.5 w-3.5" />
                              {offer.in_stock ? "Watch ₹" : "Notify Restock"}
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              disabled={!offer.in_stock || addingKey === key}
                              onClick={() =>
                                void handleAddToCart(
                                  offer.merchant_id,
                                  offer.variant_id,
                                  `${detailProduct.name} (${offer.variant_name})`
                                )
                              }
                            >
                              {addingKey === key ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <ShoppingCart className="h-3.5 w-3.5" />
                              )}
                              Add to Cart
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                <div className="flex justify-end gap-2 border-t pt-3">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => handleAskAi(detailProduct)}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Ask AI Assistant to Compare
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => setDetailProduct(null)}
                  >
                    Close
                  </Button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
