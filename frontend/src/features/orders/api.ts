import { apiFetch } from "@/lib/api-client";
import type {
  CancellationEligibilityResponse,
  CancelOrderResponse,
  GrievanceListResponse,
  GrievanceRecord,
  NotificationListResponse,
  NotificationRecord,
  OrderDetailResponse,
  OrderListResponse,
  OrderTrackingResponse,
  RefundRecord,
  ReturnEligibilityResponse,
  ReturnRecord,
} from "@/types/api";

const DEMO_TRACKING_KEY = "demo-internal-tracking-key";

export async function fetchOrders(
  userId: string,
  status?: string
): Promise<OrderListResponse> {
  const qs = new URLSearchParams({ user_id: userId });
  if (status) qs.set("status", status);
  return apiFetch<OrderListResponse>(`/api/v1/orders?${qs.toString()}`);
}

export async function fetchOrderDetail(
  orderId: string,
  userId?: string
): Promise<OrderDetailResponse> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<OrderDetailResponse>(`/api/v1/orders/${orderId}${qs}`);
}

export async function fetchOrderTracking(
  orderId: string,
  userId?: string
): Promise<OrderTrackingResponse> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<OrderTrackingResponse>(`/api/v1/orders/${orderId}/tracking${qs}`);
}

export async function simulateTrackingEvent(
  orderId: string,
  payload: {
    event_type: string;
    shipment_id?: string | null;
    location?: string;
    description?: string;
  }
): Promise<OrderTrackingResponse> {
  return apiFetch<OrderTrackingResponse>(`/api/v1/orders/${orderId}/tracking/events`, {
    method: "POST",
    headers: { "X-Internal-API-Key": DEMO_TRACKING_KEY },
    body: JSON.stringify(payload),
  });
}

export async function fetchCancelEligibility(
  orderId: string,
  userId: string
): Promise<CancellationEligibilityResponse> {
  return apiFetch<CancellationEligibilityResponse>(
    `/api/v1/orders/${orderId}/cancel-eligibility?user_id=${encodeURIComponent(userId)}`
  );
}

export async function cancelOrderRequest(
  orderId: string,
  payload: {
    user_id: string;
    reason: string;
    order_item_ids?: string[];
    idempotency_key?: string;
  }
): Promise<CancelOrderResponse> {
  return apiFetch<CancelOrderResponse>(`/api/v1/orders/${orderId}/cancel`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchReturnEligibility(
  orderId: string,
  userId: string
): Promise<ReturnEligibilityResponse> {
  return apiFetch<ReturnEligibilityResponse>(
    `/api/v1/orders/${orderId}/return-eligibility?user_id=${encodeURIComponent(userId)}`
  );
}

export async function fetchOrderReturns(
  orderId: string,
  userId?: string
): Promise<{ order_id: string; returns: ReturnRecord[] }> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<{ order_id: string; returns: ReturnRecord[] }>(
    `/api/v1/orders/${orderId}/returns${qs}`
  );
}

export async function createReturnOrExchange(
  orderId: string,
  payload: {
    user_id: string;
    order_item_id?: string;
    quantity?: number;
    return_type: "RETURN" | "EXCHANGE";
    reason_code: string;
    reason_details?: string;
    replacement_variant_id?: string;
    idempotency_key?: string;
  }
): Promise<ReturnRecord> {
  return apiFetch<ReturnRecord>(`/api/v1/orders/${orderId}/returns`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function approveReturnRequest(
  returnId: string,
  reviewerId = "demo-ops-reviewer"
): Promise<ReturnRecord> {
  return apiFetch<ReturnRecord>(`/api/v1/returns/${returnId}/approve`, {
    method: "POST",
    body: JSON.stringify({ reviewer_id: reviewerId, notes: "Approved in Orders UI" }),
  });
}

export async function simulateReturnPickupEvent(
  returnId: string,
  eventType: "RETURN_PICKUP_SCHEDULED" | "RETURN_IN_TRANSIT" | "RETURN_RECEIVED"
): Promise<ReturnRecord> {
  return apiFetch<ReturnRecord>(`/api/v1/returns/${returnId}/pickup/events`, {
    method: "POST",
    headers: { "X-Internal-API-Key": DEMO_TRACKING_KEY },
    body: JSON.stringify({ event_type: eventType }),
  });
}

export async function fetchOrderRefunds(
  orderId: string,
  userId?: string
): Promise<RefundRecord[]> {
  const qs = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
  return apiFetch<RefundRecord[]>(`/api/v1/orders/${orderId}/refunds${qs}`);
}

export async function initiateRefundRequest(
  orderId: string,
  payload: {
    user_id: string;
    amount?: string;
    reason: string;
    return_id?: string;
    auto_dispatch_sandbox?: boolean;
    simulate_outcome?: "SUCCEEDED" | "FAILED" | "PROCESSING";
    idempotency_key?: string;
  }
): Promise<RefundRecord> {
  return apiFetch<RefundRecord>(`/api/v1/orders/${orderId}/refunds`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function approveRefundRequest(
  refundId: string,
  payload: {
    approver_id: string;
    approved: boolean;
    notes?: string;
    auto_dispatch_sandbox?: boolean;
  }
): Promise<RefundRecord> {
  return apiFetch<RefundRecord>(`/api/v1/refunds/${refundId}/approve`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchGrievances(params: {
  userId?: string;
  orderId?: string;
}): Promise<GrievanceListResponse> {
  const qs = new URLSearchParams();
  if (params.userId) qs.set("user_id", params.userId);
  if (params.orderId) qs.set("order_id", params.orderId);
  return apiFetch<GrievanceListResponse>(`/api/v1/igm/issues?${qs.toString()}`);
}

export async function createGrievanceIssue(payload: {
  user_id: string;
  order_id: string;
  shipment_id?: string;
  category: string;
  description: string;
}): Promise<GrievanceRecord> {
  return apiFetch<GrievanceRecord>("/api/v1/igm/issues", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function escalateGrievanceIssue(
  issueId: string,
  payload: { user_id?: string; reason: string }
): Promise<GrievanceRecord> {
  return apiFetch<GrievanceRecord>(`/api/v1/igm/issues/${issueId}/escalate`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resolveGrievanceIssue(
  issueId: string,
  resolutionSummary: string
): Promise<GrievanceRecord> {
  return apiFetch<GrievanceRecord>(`/api/v1/igm/issues/${issueId}/resolve`, {
    method: "POST",
    body: JSON.stringify({ resolution_summary: resolutionSummary }),
  });
}

export async function fetchNotifications(
  userId: string
): Promise<NotificationListResponse> {
  return apiFetch<NotificationListResponse>(
    `/api/v1/notifications?user_id=${encodeURIComponent(userId)}`
  );
}

export async function markNotificationRead(
  notificationId: string,
  userId: string
): Promise<NotificationRecord> {
  return apiFetch<NotificationRecord>(
    `/api/v1/notifications/${notificationId}/read?user_id=${encodeURIComponent(userId)}`,
    { method: "PATCH" }
  );
}
