import { apiFetch } from "@/lib/api-client";
import type {
  AutoPayCapabilitiesResponse,
  PaymentProviderId,
  PaymentProvidersListResponse,
  PaymentReceiptResponse,
  ProviderWebhookResponse,
  SettlementBatchRead,
  SettlementExceptionRead,
  UpiAppChoice,
  UpiPaymentInitiationResponse,
  UpiRefundRead,
  UpiReturnResponse,
} from "@/types/api";

export async function fetchPaymentProviders(): Promise<PaymentProvidersListResponse> {
  return apiFetch<PaymentProvidersListResponse>("/api/v1/payments/providers");
}

export async function fetchAutoPayCapabilities(): Promise<AutoPayCapabilitiesResponse> {
  return apiFetch<AutoPayCapabilitiesResponse>(
    "/api/v1/payments/autopay/capabilities"
  );
}

export async function initiateUpiIntent(payload: {
  user_id: string;
  checkout_id: string;
  idempotency_key: string;
  provider?: PaymentProviderId;
  upi_app?: UpiAppChoice;
  expected_amount_inr?: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
  return_url?: string;
}): Promise<UpiPaymentInitiationResponse> {
  return apiFetch<UpiPaymentInitiationResponse>("/api/v1/payments/upi/intent", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function initiateUpiCollect(payload: {
  user_id: string;
  checkout_id: string;
  vpa: string;
  idempotency_key: string;
  provider?: PaymentProviderId;
  expected_amount_inr?: string;
  explicit_user_confirmation: boolean;
  confirmation_actor?: "USER" | "AGENT" | "SYSTEM";
}): Promise<UpiPaymentInitiationResponse> {
  return apiFetch<UpiPaymentInitiationResponse>(
    "/api/v1/payments/upi/collect",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function verifyUpiReturn(
  paymentReference: string,
  payload: {
    user_id: string;
    client_reported_status?: "SUCCESS" | "PENDING" | "FAILED" | "CANCELLED";
  }
): Promise<UpiReturnResponse> {
  return apiFetch<UpiReturnResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}/return`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function fetchUpiPaymentReceipt(
  paymentReference: string,
  userId: string
): Promise<PaymentReceiptResponse> {
  return apiFetch<PaymentReceiptResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}?user_id=${encodeURIComponent(userId)}`
  );
}

export async function triggerUpiSandboxWebhook(payload: {
  payment_reference: string;
  user_id: string;
  event_type:
    | "payment.pending"
    | "payment.captured"
    | "payment.failed"
    | "payment.expired"
    | "refund.succeeded"
    | "refund.failed";
  event_id?: string;
  provider_refund_id?: string;
}): Promise<ProviderWebhookResponse> {
  const qs = new URLSearchParams({
    user_id: payload.user_id,
    event_type: payload.event_type,
  });
  if (payload.event_id) qs.set("event_id", payload.event_id);
  if (payload.provider_refund_id)
    qs.set("provider_refund_id", payload.provider_refund_id);
  return apiFetch<ProviderWebhookResponse>(
    `/api/v1/payments/upi/${encodeURIComponent(payload.payment_reference)}/simulate-webhook?${qs.toString()}`,
    { method: "POST" }
  );
}

export async function initiateUpiRefund(
  paymentReference: string,
  payload: {
    user_id: string;
    amount_inr?: string;
    reason: string;
    idempotency_key: string;
  }
): Promise<UpiRefundRead> {
  return apiFetch<UpiRefundRead>(
    `/api/v1/payments/upi/${encodeURIComponent(paymentReference)}/refunds`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function importSettlementReport(payload: {
  provider?: PaymentProviderId;
  report_reference: string;
  report_date: string;
  auto_generate_from_sandbox?: boolean;
  rows?: Array<Record<string, unknown>>;
}): Promise<SettlementBatchRead> {
  return apiFetch<SettlementBatchRead>("/api/v1/payments/settlements/import", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchSettlementBatches(): Promise<SettlementBatchRead[]> {
  return apiFetch<SettlementBatchRead[]>("/api/v1/payments/settlements/batches");
}

export async function fetchSettlementExceptions(
  batchId?: string
): Promise<SettlementExceptionRead[]> {
  const qs = batchId ? `?batch_id=${encodeURIComponent(batchId)}` : "";
  return apiFetch<SettlementExceptionRead[]>(
    `/api/v1/payments/settlements/exceptions${qs}`
  );
}
