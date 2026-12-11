import { apiFetch } from "@/lib/api-client";
import type {
  AgentChatResponse,
  CartSummary,
  DemoUserSummary,
} from "@/types/api";

export async function fetchDemoUsers(): Promise<DemoUserSummary[]> {
  return apiFetch<DemoUserSummary[]>("/api/v1/users?limit=10");
}

export async function sendAgentChatMessage(payload: {
  user_id: string;
  session_id: string;
  message: string;
  language: string;
}): Promise<AgentChatResponse> {
  return apiFetch<AgentChatResponse>("/api/v1/agents/chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function addProductToCart(payload: {
  user_id: string;
  merchant_id: string;
  product_variant_id: string;
  quantity: number;
}): Promise<CartSummary> {
  return apiFetch<CartSummary>("/api/v1/cart/items", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchUserCart(userId: string): Promise<CartSummary> {
  return apiFetch<CartSummary>(`/api/v1/cart/${userId}`);
}
