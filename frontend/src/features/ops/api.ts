import { apiFetch } from "@/lib/api-client";
import type {
  CatalogQualityReportRead,
  FraudRiskFindingRead,
  GrowthCampaignRead,
  GrowthInsightsResponse,
  MerchantOnboardingJobRead,
  OpsAgentRead,
  OpsApprovalRead,
  OpsControlRead,
  OpsExecutionRead,
  OpsIncidentRead,
  OpsOverviewResponse,
  OpsRemediationRead,
  OpsRole,
  ReconciliationBatchRead,
} from "@/types/api";

export interface OpsAuthContext {
  apiKey?: string;
  role: OpsRole;
  actor: string;
}

const DEFAULT_DEMO_OPS_KEY = "demo-ops-admin-key";

function opsHeaders(auth: OpsAuthContext): HeadersInit {
  return {
    "X-Ops-API-Key": auth.apiKey ?? DEFAULT_DEMO_OPS_KEY,
    "X-Ops-Role": auth.role,
    "X-Ops-Actor": auth.actor,
  };
}

export async function fetchOpsOverview(
  auth: OpsAuthContext
): Promise<OpsOverviewResponse> {
  return apiFetch<OpsOverviewResponse>("/api/v1/ops/overview", {
    headers: opsHeaders(auth),
  });
}

export async function setGlobalKillSwitch(
  auth: OpsAuthContext,
  payload: { enabled: boolean; reason: string }
): Promise<OpsControlRead> {
  return apiFetch<OpsControlRead>("/api/v1/ops/kill-switch", {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify(payload),
  });
}

export async function fetchOpsAgents(
  auth: OpsAuthContext
): Promise<OpsAgentRead[]> {
  return apiFetch<OpsAgentRead[]>("/api/v1/ops/agents", {
    headers: opsHeaders(auth),
  });
}

export async function fetchAgentExecutions(
  auth: OpsAuthContext,
  agentId: string
): Promise<OpsExecutionRead[]> {
  return apiFetch<OpsExecutionRead[]>(`/api/v1/ops/agents/${agentId}/executions`, {
    headers: opsHeaders(auth),
  });
}

export async function runOpsAgent(
  auth: OpsAuthContext,
  agentId: string,
  payload: {
    trigger_type?: "MANUAL" | "SCHEDULED" | "EVENT";
    trigger_reference?: string;
    idempotency_key?: string;
  } = {}
): Promise<OpsExecutionRead> {
  return apiFetch<OpsExecutionRead>(`/api/v1/ops/agents/${agentId}/run`, {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify({ trigger_type: "MANUAL", ...payload }),
  });
}

export async function pauseOpsAgent(
  auth: OpsAuthContext,
  agentId: string,
  reason: string
): Promise<OpsAgentRead> {
  return apiFetch<OpsAgentRead>(`/api/v1/ops/agents/${agentId}/pause`, {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify({ reason }),
  });
}

export async function resumeOpsAgent(
  auth: OpsAuthContext,
  agentId: string
): Promise<OpsAgentRead> {
  return apiFetch<OpsAgentRead>(`/api/v1/ops/agents/${agentId}/resume`, {
    method: "POST",
    headers: opsHeaders(auth),
  });
}

export async function simulateSreFailure(
  auth: OpsAuthContext,
  payload: {
    failure_type: string;
    component: string;
    error_count: number;
    latency_ms: number;
    auto_run_sre?: boolean;
  }
): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>("/api/v1/ops/sre/simulate-failure", {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify(payload),
  });
}

export async function fetchOpsIncidents(
  auth: OpsAuthContext,
  params?: { status?: string; severity?: string }
): Promise<{ total: number; incidents: OpsIncidentRead[] }> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.severity) qs.set("severity", params.severity);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<{ total: number; incidents: OpsIncidentRead[] }>(
    `/api/v1/ops/incidents${suffix}`,
    { headers: opsHeaders(auth) }
  );
}

export async function acknowledgeOpsIncident(
  auth: OpsAuthContext,
  incidentId: string,
  notes?: string
): Promise<OpsIncidentRead> {
  return apiFetch<OpsIncidentRead>(
    `/api/v1/ops/incidents/${incidentId}/acknowledge`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify({ notes }),
    }
  );
}

export async function resolveOpsIncident(
  auth: OpsAuthContext,
  incidentId: string,
  resolutionSummary: string
): Promise<OpsIncidentRead> {
  return apiFetch<OpsIncidentRead>(
    `/api/v1/ops/incidents/${incidentId}/resolve`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify({ resolution_summary: resolutionSummary }),
    }
  );
}

export async function remediateOpsIncident(
  auth: OpsAuthContext,
  incidentId: string,
  payload: { action_type: string; parameters?: Record<string, unknown>; notes?: string }
): Promise<OpsRemediationRead> {
  return apiFetch<OpsRemediationRead>(
    `/api/v1/ops/incidents/${incidentId}/remediate`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify(payload),
    }
  );
}

export async function onboardMerchant(
  auth: OpsAuthContext,
  merchantId: string,
  payload: { feed_format?: "CSV" | "JSON" | "API"; auto_activate_if_valid?: boolean } = {}
): Promise<MerchantOnboardingJobRead> {
  return apiFetch<MerchantOnboardingJobRead>(
    `/api/v1/ops/merchants/${merchantId}/onboard`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify(payload),
    }
  );
}

export async function analyzeCatalogFeed(
  auth: OpsAuthContext,
  payload: {
    merchant_id: string;
    source_type: "CSV" | "JSON";
    csv_content?: string;
    json_records?: Array<Record<string, unknown>>;
    ingest_accepted?: boolean;
  }
): Promise<CatalogQualityReportRead> {
  return apiFetch<CatalogQualityReportRead>("/api/v1/ops/catalog/analyze", {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify(payload),
  });
}

export async function fetchCatalogReports(
  auth: OpsAuthContext
): Promise<{ total: number; reports: CatalogQualityReportRead[] }> {
  return apiFetch<{ total: number; reports: CatalogQualityReportRead[] }>(
    "/api/v1/ops/catalog/reports",
    { headers: opsHeaders(auth) }
  );
}

export async function fetchGrowthInsights(
  auth: OpsAuthContext
): Promise<GrowthInsightsResponse> {
  return apiFetch<GrowthInsightsResponse>("/api/v1/ops/growth/insights", {
    headers: opsHeaders(auth),
  });
}

export async function recommendGrowthCampaign(
  auth: OpsAuthContext,
  payload: {
    campaign_type: string;
    target_cohort: string;
    budget_cap_inr: string;
    discount_pct: string;
    max_discount_per_order_inr: string;
    max_discount_per_customer_inr: string;
  }
): Promise<GrowthCampaignRead> {
  return apiFetch<GrowthCampaignRead>("/api/v1/ops/growth/campaigns/recommend", {
    method: "POST",
    headers: opsHeaders(auth),
    body: JSON.stringify(payload),
  });
}

export async function fetchGrowthCampaigns(
  auth: OpsAuthContext
): Promise<{ total: number; campaigns: GrowthCampaignRead[] }> {
  return apiFetch<{ total: number; campaigns: GrowthCampaignRead[] }>(
    "/api/v1/ops/growth/campaigns",
    { headers: opsHeaders(auth) }
  );
}

export async function approveGrowthCampaign(
  auth: OpsAuthContext,
  campaignId: string,
  notes?: string
): Promise<GrowthCampaignRead> {
  return apiFetch<GrowthCampaignRead>(
    `/api/v1/ops/growth/campaigns/${campaignId}/approve`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify({ notes }),
    }
  );
}

export async function activateGrowthCampaign(
  auth: OpsAuthContext,
  campaignId: string
): Promise<GrowthCampaignRead> {
  return apiFetch<GrowthCampaignRead>(
    `/api/v1/ops/growth/campaigns/${campaignId}/activate`,
    { method: "POST", headers: opsHeaders(auth) }
  );
}

export async function runFinanceReconciliation(
  auth: OpsAuthContext,
  periodDays = 30
): Promise<ReconciliationBatchRead> {
  return apiFetch<ReconciliationBatchRead>(
    "/api/v1/ops/finance/reconciliation/run",
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify({ period_days: periodDays, run_fraud_scan: true }),
    }
  );
}

export async function fetchReconciliationBatches(
  auth: OpsAuthContext
): Promise<{ total: number; batches: ReconciliationBatchRead[] }> {
  return apiFetch<{ total: number; batches: ReconciliationBatchRead[] }>(
    "/api/v1/ops/finance/reconciliation",
    { headers: opsHeaders(auth) }
  );
}

export async function fetchRiskFindings(
  auth: OpsAuthContext
): Promise<{ total: number; findings: FraudRiskFindingRead[] }> {
  return apiFetch<{ total: number; findings: FraudRiskFindingRead[] }>(
    "/api/v1/ops/finance/risk-findings",
    { headers: opsHeaders(auth) }
  );
}

export async function reviewRiskFinding(
  auth: OpsAuthContext,
  findingId: string,
  payload: {
    review_status: "UNDER_INVESTIGATION" | "CONFIRMED_RISK" | "CLEARED" | "ESCALATED";
    review_notes: string;
  }
): Promise<FraudRiskFindingRead> {
  return apiFetch<FraudRiskFindingRead>(
    `/api/v1/ops/finance/risk-findings/${findingId}/review`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify(payload),
    }
  );
}

export async function fetchOpsApprovals(
  auth: OpsAuthContext
): Promise<{ total: number; approvals: OpsApprovalRead[] }> {
  return apiFetch<{ total: number; approvals: OpsApprovalRead[] }>(
    "/api/v1/ops/approvals",
    { headers: opsHeaders(auth) }
  );
}

export async function decideOpsApproval(
  auth: OpsAuthContext,
  approvalId: string,
  decision: "approve" | "reject",
  notes?: string
): Promise<OpsApprovalRead> {
  return apiFetch<OpsApprovalRead>(
    `/api/v1/ops/approvals/${approvalId}/${decision}`,
    {
      method: "POST",
      headers: opsHeaders(auth),
      body: JSON.stringify({ notes }),
    }
  );
}
