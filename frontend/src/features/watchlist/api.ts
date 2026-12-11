import { apiFetch } from "@/lib/api-client";
import type {
  NotificationRecord,
  ProductPriceHistoryResponse,
  WatchdogPollRunRead,
  WatchdogStatusResponse,
  WatchRuleEventRead,
  WatchRuleRead,
  WatchRuleType,
} from "@/types/api";

export async function createWatchRule(payload: {
  user_id: string;
  product_id: string;
  product_variant_id?: string | null;
  merchant_id?: string | null;
  rule_type: WatchRuleType;
  target_price?: string | number | null;
  notification_channels?: ("IN_APP" | "WHATSAPP")[];
  expires_in_days?: number;
}): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>("/api/v1/watchdog/rules", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchWatchRules(
  userId: string,
  statusFilter?: string
): Promise<WatchRuleRead[]> {
  const qs = new URLSearchParams({ user_id: userId });
  if (statusFilter) qs.set("status", statusFilter);
  return apiFetch<WatchRuleRead[]>(`/api/v1/watchdog/rules?${qs.toString()}`);
}

export async function updateWatchRule(
  ruleId: string,
  payload: {
    user_id: string;
    target_price?: string | number;
    notification_channels?: ("IN_APP" | "WHATSAPP")[];
  }
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(`/api/v1/watchdog/rules/${ruleId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function pauseWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(`/api/v1/watchdog/rules/${ruleId}/pause`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export async function resumeWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(`/api/v1/watchdog/rules/${ruleId}/resume`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export async function deleteWatchRule(
  ruleId: string,
  userId: string
): Promise<WatchRuleRead> {
  return apiFetch<WatchRuleRead>(
    `/api/v1/watchdog/rules/${ruleId}?user_id=${encodeURIComponent(userId)}`,
    { method: "DELETE" }
  );
}

export async function fetchWatchRuleEvents(
  ruleId: string,
  userId: string
): Promise<WatchRuleEventRead[]> {
  return apiFetch<WatchRuleEventRead[]>(
    `/api/v1/watchdog/rules/${ruleId}/events?user_id=${encodeURIComponent(userId)}`
  );
}

export async function fetchProductPriceHistory(
  productId: string,
  variantId?: string | null
): Promise<ProductPriceHistoryResponse> {
  const qs = new URLSearchParams();
  if (variantId) qs.set("product_variant_id", variantId);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ProductPriceHistoryResponse>(
    `/api/v1/watchdog/products/${productId}/price-history${suffix}`
  );
}

export async function fetchWatchdogStatus(): Promise<WatchdogStatusResponse> {
  return apiFetch<WatchdogStatusResponse>("/api/v1/watchdog/status");
}

export async function triggerWatchdogPoll(): Promise<WatchdogPollRunRead> {
  return apiFetch<WatchdogPollRunRead>("/api/v1/watchdog/poll", {
    method: "POST",
    body: JSON.stringify({ trigger_source: "MANUAL" }),
  });
}

export async function setWatchdogWhatsappConsent(payload: {
  user_id: string;
  granted: boolean;
}): Promise<{ user_id: string; consent_type: string; granted: boolean }> {
  return apiFetch("/api/v1/watchdog/consent", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchWatchdogNotifications(
  userId: string
): Promise<NotificationRecord[]> {
  return apiFetch<NotificationRecord[]>(
    `/api/v1/watchdog/notifications?user_id=${encodeURIComponent(userId)}`
  );
}
