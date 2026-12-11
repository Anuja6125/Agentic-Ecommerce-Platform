import { apiFetch } from "@/lib/api-client";
import type {
  CatalogCategoryItem,
  CatalogSearchResponse,
  ProductIntelligenceDetail,
} from "@/types/api";

export interface CatalogSearchParams {
  q?: string;
  category?: string;
  brand?: string;
  merchant_id?: string;
  min_price?: string;
  max_price?: string;
  in_stock?: boolean;
  size?: string;
  min_rating?: string;
  sort_by?: "relevance" | "price_asc" | "price_desc" | "rating" | "popularity";
  limit?: number;
  offset?: number;
}

export async function searchCatalogProducts(
  params: CatalogSearchParams
): Promise<CatalogSearchResponse> {
  const qs = new URLSearchParams();
  if (params.q && params.q.trim()) qs.set("q", params.q.trim());
  if (params.category) qs.set("category", params.category);
  if (params.brand) qs.set("brand", params.brand);
  if (params.merchant_id) qs.set("merchant_id", params.merchant_id);
  if (params.min_price) qs.set("min_price", params.min_price);
  if (params.max_price) qs.set("max_price", params.max_price);
  if (params.in_stock) qs.set("in_stock", "true");
  if (params.size) qs.set("size", params.size);
  if (params.min_rating) qs.set("min_rating", params.min_rating);
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  qs.set("limit", String(params.limit ?? 24));
  qs.set("offset", String(params.offset ?? 0));

  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<CatalogSearchResponse>(`/api/v1/catalog/search${suffix}`);
}

export async function fetchCatalogCategories(): Promise<CatalogCategoryItem[]> {
  return apiFetch<CatalogCategoryItem[]>("/api/v1/catalog/categories");
}

export async function fetchCatalogProductDetail(
  productId: string
): Promise<ProductIntelligenceDetail> {
  return apiFetch<ProductIntelligenceDetail>(
    `/api/v1/catalog/products/${productId}`
  );
}
