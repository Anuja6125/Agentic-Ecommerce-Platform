import { apiFetch } from "@/lib/api-client";
import type {
  OndcCancelResponse,
  OndcConfirmResponse,
  OndcDeadLetterRead,
  OndcInitResponse,
  OndcNetworkHealthResponse,
  OndcSearchResponse,
  OndcSelectResponse,
  OndcStatusResponse,
  OndcTransactionDetailResponse,
  OndcTransactionSummaryRead,
  OndcUpdateResponse,
} from "@/types/api";

export async function fetchOndcHealth(): Promise<OndcNetworkHealthResponse> {
  return apiFetch<OndcNetworkHealthResponse>("/api/v1/ondc/health");
}

export async function fetchOndcTransactions(
  userId?: string
): Promise<OndcTransactionSummaryRead[]> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<OndcTransactionSummaryRead[]>(`/api/v1/ondc/transactions${qs}`);
}

export async function fetchOndcTransactionDetail(
  transactionId: string,
  userId?: string
): Promise<OndcTransactionDetailResponse> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<OndcTransactionDetailResponse>(
    `/api/v1/ondc/transactions/${encodeURIComponent(transactionId)}${qs}`
  );
}

export async function fetchOndcDeadLetters(
  transactionId?: string
): Promise<OndcDeadLetterRead[]> {
  const qs = transactionId
    ? `?transaction_id=${encodeURIComponent(transactionId)}`
    : "";
  return apiFetch<OndcDeadLetterRead[]>(`/api/v1/ondc/dead-letters${qs}`);
}

export async function executeOndcSearch(payload: {
  user_id: string;
  query: string;
  city?: string;
  max_price_inr?: string | number;
}): Promise<OndcSearchResponse> {
  return apiFetch<OndcSearchResponse>("/api/v1/ondc/search", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcSelect(payload: {
  user_id: string;
  transaction_id: string;
  items: Array<{
    bpp_id: string;
    provider_id: string;
    item_id: string;
    fulfillment_id: string;
    quantity: number;
  }>;
}): Promise<OndcSelectResponse> {
  return apiFetch<OndcSelectResponse>("/api/v1/ondc/select", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcInit(payload: {
  user_id: string;
  transaction_id: string;
  payment_method?: "UPI" | "CARD" | "NETBANKING" | "WALLET";
}): Promise<OndcInitResponse> {
  return apiFetch<OndcInitResponse>("/api/v1/ondc/init", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcConfirm(payload: {
  user_id: string;
  transaction_id: string;
  idempotency_key: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
  payment_method?: "UPI" | "CARD" | "NETBANKING" | "WALLET";
}): Promise<OndcConfirmResponse> {
  return apiFetch<OndcConfirmResponse>("/api/v1/ondc/confirm", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcStatus(payload: {
  user_id: string;
  transaction_id: string;
  bpp_id?: string;
  simulate_next_state?: string;
}): Promise<OndcStatusResponse> {
  return apiFetch<OndcStatusResponse>("/api/v1/ondc/status", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcCancel(payload: {
  user_id: string;
  transaction_id: string;
  bpp_id?: string;
  cancellation_reason_id?: string;
  reason_description?: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
  idempotency_key: string;
}): Promise<OndcCancelResponse> {
  return apiFetch<OndcCancelResponse>("/api/v1/ondc/cancel", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function executeOndcUpdate(payload: {
  user_id: string;
  transaction_id: string;
  bpp_id: string;
  update_target: "fulfillment" | "billing" | "item";
  instructions: string;
  idempotency_key: string;
}): Promise<OndcUpdateResponse> {
  return apiFetch<OndcUpdateResponse>("/api/v1/ondc/update", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
