import { apiFetch } from "@/lib/api-client";
import type { SystemHealthResponse } from "@/types/api";

export async function fetchSystemHealth(): Promise<SystemHealthResponse> {
  return apiFetch<SystemHealthResponse>("/health");
}
