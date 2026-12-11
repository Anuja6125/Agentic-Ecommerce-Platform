"use client";

import {
  Activity,
  AlertOctagon,
  AlertTriangle,
  Bot,
  CheckCircle2,
  FileSpreadsheet,
  Loader2,
  PauseCircle,
  PlayCircle,
  Power,
  RefreshCw,
  Scale,
  ShieldCheck,
  TrendingUp,
} from "lucide-react";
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
  acknowledgeOpsIncident,
  activateGrowthCampaign,
  analyzeCatalogFeed,
  approveGrowthCampaign,
  decideOpsApproval,
  fetchAgentExecutions,
  fetchCatalogReports,
  fetchGrowthCampaigns,
  fetchGrowthInsights,
  fetchOpsApprovals,
  fetchOpsIncidents,
  fetchOpsOverview,
  fetchReconciliationBatches,
  fetchRiskFindings,
  pauseOpsAgent,
  recommendGrowthCampaign,
  remediateOpsIncident,
  resolveOpsIncident,
  resumeOpsAgent,
  reviewRiskFinding,
  runFinanceReconciliation,
  runOpsAgent,
  setGlobalKillSwitch,
  simulateSreFailure,
  type OpsAuthContext,
} from "@/features/ops/api";
import { ApiError, apiFetch } from "@/lib/api-client";
import type {
  CatalogQualityReportRead,
  FraudRiskFindingRead,
  GrowthCampaignRead,
  GrowthInsightsResponse,
  OpsApprovalRead,
  OpsExecutionRead,
  OpsIncidentRead,
  OpsOverviewResponse,
  OpsRole,
  ReconciliationBatchRead,
} from "@/types/api";

type OpsTab =
  | "overview"
  | "sre"
  | "catalog"
  | "growth"
  | "finance"
  | "approvals";

const ROLES: OpsRole[] = [
  "OPS_ADMIN",
  "SRE_ENGINEER",
  "CATALOG_OPS",
  "GROWTH_OPS",
  "FINANCE_OPS",
  "OPS_VIEWER",
];

function errText(err: unknown): string {
  if (err instanceof ApiError) {
    const p = err.payload as { message?: string } | null;
    return p?.message ?? err.message;
  }
  return err instanceof Error ? err.message : "Operations request failed.";
}

function sevBadge(sev: string): "destructive" | "secondary" | "outline" {
  if (sev === "P1" || sev === "P2" || sev === "CRITICAL" || sev === "HIGH") {
    return "destructive";
  }
  return "secondary";
}

export function OpsDashboardView() {
  const [role, setRole] = useState<OpsRole>("OPS_ADMIN");
  const [activeTab, setActiveTab] = useState<OpsTab>("overview");
  const [searchFilter, setSearchFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  const [overview, setOverview] = useState<OpsOverviewResponse | null>(null);
  const [incidents, setIncidents] = useState<OpsIncidentRead[]>([]);
  const [catalogReports, setCatalogReports] = useState<
    CatalogQualityReportRead[]
  >([]);
  const [growthInsights, setGrowthInsights] =
    useState<GrowthInsightsResponse | null>(null);
  const [campaigns, setCampaigns] = useState<GrowthCampaignRead[]>([]);
  const [reconciliations, setReconciliations] = useState<
    ReconciliationBatchRead[]
  >([]);
  const [riskFindings, setRiskFindings] = useState<FraudRiskFindingRead[]>([]);
  const [approvals, setApprovals] = useState<OpsApprovalRead[]>([]);
  const [selectedAgentExecs, setSelectedAgentExecs] = useState<{
    agentName: string;
    executions: OpsExecutionRead[];
  } | null>(null);
  const [merchants, setMerchants] = useState<
    Array<{ id: string; name: string; integration_type: string }>
  >([]);

  const auth: OpsAuthContext = {
    role,
    actor: `ui:${role.toLowerCase()}`,
  };

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const ctx: OpsAuthContext = {
        role,
        actor: `ui:${role.toLowerCase()}`,
      };
      const [ov, inc, rep, ins, cmp, rec, rsk, apr, mList] = await Promise.all([
        fetchOpsOverview(ctx),
        fetchOpsIncidents(ctx),
        fetchCatalogReports(ctx),
        fetchGrowthInsights(ctx),
        fetchGrowthCampaigns(ctx),
        fetchReconciliationBatches(ctx),
        fetchRiskFindings(ctx),
        fetchOpsApprovals(ctx),
        apiFetch<Array<{ id: string; name: string; integration_type: string }>>(
          "/api/v1/merchants"
        ),
      ]);
      setOverview(ov);
      setIncidents(inc.incidents);
      setCatalogReports(rep.reports);
      setGrowthInsights(ins);
      setCampaigns(cmp.campaigns);
      setReconciliations(rec.batches);
      setRiskFindings(rsk.findings);
      setApprovals(apr.approvals);
      setMerchants(mList);
    } catch (err) {
      setBanner({ kind: "error", text: errText(err) });
    } finally {
      setLoading(false);
    }
  }, [role]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const execAction = async (key: string, fn: () => Promise<string>) => {
    setBusy(key);
    setBanner(null);
    try {
      const msg = await fn();
      setBanner({ kind: "success", text: msg });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "error", text: errText(err) });
    } finally {
      setBusy(null);
    }
  };

  const loadExecs = async (agentId: string, agentName: string) => {
    try {
      const list = await fetchAgentExecutions(auth, agentId);
      setSelectedAgentExecs({ agentName, executions: list });
    } catch (err) {
      setBanner({ kind: "error", text: errText(err) });
    }
  };

  const q = searchFilter.trim().toLowerCase();
  const filteredIncidents = incidents.filter(
    (i) =>
      !q ||
      i.title.toLowerCase().includes(q) ||
      i.incident_number.toLowerCase().includes(q) ||
      i.affected_component.toLowerCase().includes(q)
  );
  const filteredFindings = riskFindings.filter(
    (f) =>
      !q ||
      f.rule_id.toLowerCase().includes(q) ||
      f.finding_number.toLowerCase().includes(q) ||
      f.entity_type.toLowerCase().includes(q)
  );

  const killActive = overview?.control.global_kill_switch ?? false;

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            Autonomous Operations &amp; Human Governance
          </h1>
          <p className="text-sm text-muted-foreground">
            SRE &amp; DevOps, Catalog &amp; Merchant Onboarding, Growth &amp;
            Margin Guardrails, and Finance &amp; Fraud Sentinel.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="ops-role-select" className="text-xs font-medium">
            Operator Role:
          </label>
          <select
            id="ops-role-select"
            value={role}
            onChange={(e) => setRole(e.target.value as OpsRole)}
            className="rounded-md border bg-background px-2.5 py-1.5 text-xs font-mono"
          >
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void refreshAll()}
          >
            {loading ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
            )}
            Refresh
          </Button>
          <Button
            variant="outline"
            size="sm"
            className={
              killActive
                ? "border-emerald-600 text-emerald-700"
                : "border-destructive text-destructive"
            }
            disabled={busy !== null}
            onClick={() =>
              void execAction("global-kill", async () => {
                const updated = await setGlobalKillSwitch(auth, {
                  enabled: !killActive,
                  reason: !killActive
                    ? "Operator engaged global kill switch from Governance UI"
                    : "Operator cleared global kill switch after review",
                });
                return updated.global_kill_switch
                  ? "GLOBAL KILL SWITCH ENGAGED — all autonomous ops runs blocked."
                  : "Global kill switch disengaged — autonomous agents resumed.";
              })
            }
          >
            <Power className="mr-1.5 h-3.5 w-3.5" />
            {killActive ? "Disable Global Kill Switch" : "Engage Global Kill Switch"}
          </Button>
        </div>
      </div>

      {overview && (
        <div className="rounded-lg border bg-amber-50/70 px-4 py-2.5 text-xs text-amber-900">
          <strong>Simulation Disclosure:</strong>{" "}
          {overview.simulated_integrations_notice}
        </div>
      )}

      {killActive && (
        <div className="flex items-center gap-2 rounded-lg border border-destructive bg-destructive/10 px-4 py-3 text-sm font-semibold text-destructive">
          <AlertOctagon className="h-4 w-4 shrink-0" />
          <span>
            Global Autonomous Operations Kill Switch ACTIVE (
            {overview?.control.kill_switch_reason})
          </span>
        </div>
      )}

      {banner && (
        <div
          className={`flex items-center gap-2 rounded-lg border px-4 py-3 text-sm ${
            banner.kind === "success"
              ? "border-emerald-300 bg-emerald-50 text-emerald-900"
              : "border-destructive/40 bg-destructive/10 text-destructive"
          }`}
        >
          {banner.kind === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" />
          )}
          <span>{banner.text}</span>
        </div>
      )}

      {/* KPI Summary Bar */}
      {overview && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Card>
            <CardContent className="pt-4">
              <p className="text-xs text-muted-foreground">Open Incidents</p>
              <p className="text-2xl font-bold">{overview.open_incidents}</p>
              <p className="text-[11px] text-destructive">
                {overview.p1_p2_incidents} P1/P2 critical
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="pt-4">
              <p className="text-xs text-muted-foreground">Pending Approvals</p>
              <p className="text-2xl font-bold">{overview.pending_approvals}</p>
              <p className="text-[11px] text-muted-foreground">
                Human governance gate
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="pt-4">
              <p className="text-xs text-muted-foreground">RISK_FLAGGED Queue</p>
              <p className="text-2xl font-bold">
                {overview.pending_risk_findings}
              </p>
              <p className="text-[11px] text-muted-foreground">
                Awaiting finance review
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="pt-4">
              <p className="text-xs text-muted-foreground">Active Campaigns</p>
              <p className="text-2xl font-bold">{overview.active_campaigns}</p>
              <p className="text-[11px] text-muted-foreground">
                Margin &amp; consent guarded
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="pt-4">
              <p className="text-xs text-muted-foreground">Latest Reconciliation</p>
              <p className="text-sm font-bold pt-1">
                {overview.latest_reconciliation_status ?? "NOT RUN"}
              </p>
              <p className="text-[11px] text-muted-foreground">
                Zero fake settlements
              </p>
            </CardContent>
          </Card>
        </div>
      )}

      {/* Navigation Tabs + Search */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-3">
        <div className="flex flex-wrap gap-1.5">
          {(
            [
              ["overview", "Agents & Executions", Bot],
              ["sre", `SRE Incidents (${incidents.length})`, Activity],
              ["catalog", `Catalog & Merchants (${catalogReports.length})`, FileSpreadsheet],
              ["growth", `Growth & Margin (${campaigns.length})`, TrendingUp],
              ["finance", `Finance & Risk (${riskFindings.length})`, Scale],
              [
                "approvals",
                `Approvals (${approvals.filter((a) => a.status === "PENDING").length})`,
                ShieldCheck,
              ],
            ] as const
          ).map(([id, label, Icon]) => (
            <Button
              key={id}
              size="sm"
              variant={activeTab === id ? "default" : "outline"}
              onClick={() => setActiveTab(id)}
            >
              <Icon className="mr-1.5 h-3.5 w-3.5" />
              {label}
            </Button>
          ))}
        </div>
        <input
          type="search"
          value={searchFilter}
          onChange={(e) => setSearchFilter(e.target.value)}
          placeholder="Filter incidents or risk rules..."
          className="rounded-md border bg-background px-3 py-1.5 text-xs"
        />
      </div>

      {/* TAB 1: Overview & Agents */}
      {activeTab === "overview" && overview && (
        <div className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            {overview.agents.map((ag) => (
              <Card key={ag.id}>
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center justify-between text-base">
                    <span>{ag.display_name}</span>
                    <Badge variant={ag.is_paused ? "destructive" : "default"}>
                      {ag.is_paused ? "PAUSED" : "ACTIVE"}
                    </Badge>
                  </CardTitle>
                  <CardDescription>{ag.description}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  <div className="flex flex-wrap gap-3 text-muted-foreground">
                    <span>Executions: {ag.recent_execution_count}</span>
                    <span>Last Status: {ag.last_execution_status ?? "NONE"}</span>
                  </div>
                  {ag.paused_reason && (
                    <p className="text-destructive">Paused: {ag.paused_reason}</p>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy !== null}
                      onClick={() =>
                        void execAction(`run-${ag.id}`, async () => {
                          const ex = await runOpsAgent(auth, ag.name);
                          return `${ag.display_name} completed (${ex.status}, ${ex.duration_ms ?? 0}ms).`;
                        })
                      }
                    >
                      Run Now
                    </Button>
                    {ag.is_paused ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`resume-${ag.id}`, async () => {
                            await resumeOpsAgent(auth, ag.name);
                            return `Resumed ${ag.display_name}.`;
                          })
                        }
                      >
                        <PlayCircle className="mr-1 h-3.5 w-3.5" />
                        Resume
                      </Button>
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`pause-${ag.id}`, async () => {
                            await pauseOpsAgent(
                              auth,
                              ag.name,
                              "Paused from Governance Dashboard"
                            );
                            return `Paused ${ag.display_name}.`;
                          })
                        }
                      >
                        <PauseCircle className="mr-1 h-3.5 w-3.5" />
                        Pause Agent
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void loadExecs(ag.name, ag.display_name)}
                    >
                      View Executions
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>

          {selectedAgentExecs && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">
                  Execution History — {selectedAgentExecs.agentName}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {selectedAgentExecs.executions.length === 0 ? (
                  <p className="text-muted-foreground">No executions recorded yet.</p>
                ) : (
                  selectedAgentExecs.executions.map((ex) => (
                    <div key={ex.id} className="rounded border p-3 space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold">{ex.id}</span>
                        <div className="flex gap-1.5">
                          <Badge variant="outline">{ex.trigger_type ?? "MANUAL"}</Badge>
                          <Badge>{ex.status}</Badge>
                          {ex.simulated && <Badge variant="secondary">Simulated</Badge>}
                        </div>
                      </div>
                      <p className="text-muted-foreground">
                        {ex.user_request} • {ex.duration_ms ?? 0}ms • Retries:{" "}
                        {ex.retry_count} • Tool Calls: {ex.tool_calls.length}
                      </p>
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {/* TAB 2: SRE Incidents */}
      {activeTab === "sre" && (
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Local SRE Failure Simulator (Explicitly Simulated)
              </CardTitle>
              <CardDescription>
                Trigger a deterministic simulated failure to test P1–P3 incident
                detection, safe recovery, and approval-gated high-impact actions.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={busy !== null}
                onClick={() =>
                  void execAction("sim-5xx", async () => {
                    await simulateSreFailure(auth, {
                      failure_type: "HTTP_5XX_SPIKE",
                      component: "checkout_api",
                      error_count: 8,
                      latency_ms: 2100,
                      auto_run_sre: true,
                    });
                    return "Simulated HTTP 5xx spike injected & SRE agent executed.";
                  })
                }
              >
                Simulate HTTP 5xx Spike (P1)
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy !== null}
                onClick={() =>
                  void execAction("sim-llm", async () => {
                    await simulateSreFailure(auth, {
                      failure_type: "LLM_PROVIDER_FAILURE",
                      component: "litellm_gateway",
                      error_count: 4,
                      latency_ms: 4500,
                      auto_run_sre: true,
                    });
                    return "Simulated LLM provider failure injected & detected.";
                  })
                }
              >
                Simulate LLM Failure (P2)
              </Button>
            </CardContent>
          </Card>

          <div className="space-y-3">
            {filteredIncidents.map((inc) => (
              <Card key={inc.id}>
                <CardContent className="pt-4 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge variant={sevBadge(inc.severity)}>{inc.severity}</Badge>
                      <span className="font-mono font-semibold">
                        {inc.incident_number}
                      </span>
                      <span className="font-semibold">{inc.title}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline">{inc.status}</Badge>
                      {inc.simulated && <Badge variant="secondary">Simulated</Badge>}
                    </div>
                  </div>
                  <p className="text-muted-foreground">
                    Component: <strong>{inc.affected_component}</strong> • Source:{" "}
                    {inc.detection_source} — {inc.probable_root_cause}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {inc.status === "OPEN" && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`ack-${inc.id}`, async () => {
                            await acknowledgeOpsIncident(auth, inc.id);
                            return `Acknowledged ${inc.incident_number}.`;
                          })
                        }
                      >
                        Acknowledge
                      </Button>
                    )}
                    {inc.status !== "RESOLVED" && (
                      <>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null}
                          onClick={() =>
                            void execAction(`rem-safe-${inc.id}`, async () => {
                              await remediateOpsIncident(auth, inc.id, {
                                action_type: "ACTIVATE_FALLBACK_PROVIDER",
                              });
                              return `Executed safe fallback remediation for ${inc.incident_number}.`;
                            })
                          }
                        >
                          Safe Recovery: Activate Fallback
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null}
                          onClick={() =>
                            void execAction(`rem-hi-${inc.id}`, async () => {
                              const r = await remediateOpsIncident(auth, inc.id, {
                                action_type: "RECOMMEND_SERVICE_RESTART",
                              });
                              return `Queued high-impact remediation (${r.status}) for human approval.`;
                            })
                          }
                        >
                          Request Restart (Needs Approval)
                        </Button>
                        <Button
                          size="sm"
                          disabled={busy !== null}
                          onClick={() =>
                            void execAction(`res-${inc.id}`, async () => {
                              await resolveOpsIncident(
                                auth,
                                inc.id,
                                "Resolved after safe fallback verification."
                              );
                              return `Resolved ${inc.incident_number}.`;
                            })
                          }
                        >
                          Resolve Incident
                        </Button>
                      </>
                    )}
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* TAB 3: Catalog & Merchant Onboarding */}
      {activeTab === "catalog" && (
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Catalog Intelligence &amp; Compliance Scanner
              </CardTitle>
              <CardDescription>
                Analyze a sample merchant feed containing valid items, duplicates,
                a price anomaly (&gt;30%), and a prohibited listing.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              {merchants[0] && (
                <Button
                  size="sm"
                  disabled={busy !== null}
                  onClick={() =>
                    void execAction("analyze-sample", async () => {
                      const m = merchants[0]!;
                      const rep = await analyzeCatalogFeed(auth, {
                        merchant_id: m.id,
                        source_type: "JSON",
                        ingest_accepted: false,
                        json_records: [
                          {
                            product_slug: "demo-clean-bottle",
                            product_name: "Demo Clean Steel Bottle",
                            brand: "milton",
                            category_slug: "home-kitchen",
                            sku: "DEMO-CLN-001",
                            variant_name: "750ml Silver",
                            mrp_inr: "999",
                            selling_price_inr: "799",
                            stock_quantity: "25",
                            image_url: "https://example.com/bottle.jpg",
                            attributes: '{"material":"steel"}',
                          },
                          {
                            product_slug: "demo-clean-bottle",
                            product_name: "Demo Clean Steel Bottle",
                            brand: "milton",
                            category_slug: "home-kitchen",
                            sku: "DEMO-CLN-001",
                            variant_name: "750ml Silver",
                            mrp_inr: "999",
                            selling_price_inr: "799",
                            stock_quantity: "25",
                          },
                          {
                            product_slug: "demo-fake-shoes",
                            product_name: "Nike First Copy Running Shoes",
                            brand: "Nike",
                            category_slug: "footwear",
                            sku: "DEMO-ANOM-002",
                            variant_name: "UK 9",
                            mrp_inr: "9999",
                            selling_price_inr: "1499",
                            stock_quantity: "10",
                          },
                        ],
                      });
                      return `Catalog quality report generated: Score ${rep.quality_score}/100, ${rep.accepted_products} accepted, ${rep.duplicate_products} duplicate(s), ${rep.review_required_products} flagged for review.`;
                    })
                  }
                >
                  Run Sample Catalog Compliance Analysis ({merchants[0].name})
                </Button>
              )}
            </CardContent>
          </Card>

          <div className="space-y-3">
            {catalogReports.map((rep) => (
              <Card key={rep.id}>
                <CardContent className="pt-4 text-xs space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold">
                      Report {rep.id.slice(0, 8)} ({rep.source_type})
                    </span>
                    <Badge>Quality Score: {rep.quality_score}/100</Badge>
                  </div>
                  <p className="text-muted-foreground">
                    Total: {rep.total_records} • Accepted: {rep.accepted_products}{" "}
                    • Duplicates: {rep.duplicate_products} • Review Queue:{" "}
                    {rep.review_required_products} • Price Anomalies:{" "}
                    {rep.price_anomalies} • Prohibited/Counterfeit:{" "}
                    {rep.prohibited_flagged + rep.counterfeit_flagged}
                  </p>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* TAB 4: Growth & Margin */}
      {activeTab === "growth" && (
        <div className="space-y-4">
          {growthInsights && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">
                  Live PostgreSQL Growth &amp; Margin Insights
                </CardTitle>
                <CardDescription>
                  Abandonment {growthInsights.abandonment_rate_pct}% • Conversion{" "}
                  {growthInsights.checkout_conversion_pct}% • AOV ₹
                  {growthInsights.average_order_value_inr} • Refund Rate{" "}
                  {growthInsights.refund_rate_pct}%
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <ul className="list-disc pl-4 space-y-1 text-muted-foreground">
                  {growthInsights.recommended_opportunities.map((op) => (
                    <li key={op}>{op}</li>
                  ))}
                </ul>
                <Button
                  size="sm"
                  disabled={busy !== null}
                  onClick={() =>
                    void execAction("rec-camp", async () => {
                      const c = await recommendGrowthCampaign(auth, {
                        campaign_type: "ABANDONED_CART",
                        target_cohort: `cart_recovery_${Date.now().toString().slice(-4)}`,
                        budget_cap_inr: "2500.00",
                        discount_pct: "10.00",
                        max_discount_per_order_inr: "400.00",
                        max_discount_per_customer_inr: "800.00",
                      });
                      return `Recommended campaign ${c.campaign_code} (${c.status}, est margin ${c.estimated_margin_pct}%).`;
                    })
                  }
                >
                  Recommend Margin-Guarded Cart Recovery Campaign
                </Button>
              </CardContent>
            </Card>
          )}

          <div className="space-y-3">
            {campaigns.map((c) => (
              <Card key={c.id}>
                <CardContent className="pt-4 text-xs space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">
                      {c.campaign_code} — {c.name}
                    </span>
                    <div className="flex gap-1.5">
                      <Badge>{c.status}</Badge>
                      <Badge variant="secondary">Simulated Delivery</Badge>
                    </div>
                  </div>
                  <p className="text-muted-foreground">
                    Budget ₹{c.spent_inr} / ₹{c.budget_cap_inr} • Discount{" "}
                    {c.discount_pct}% • Est Margin {c.estimated_margin_pct}% (Min{" "}
                    {c.min_margin_pct}%)
                  </p>
                  <div className="flex gap-2">
                    {c.status === "PENDING_APPROVAL" && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`app-c-${c.id}`, async () => {
                            await approveGrowthCampaign(
                              auth,
                              c.id,
                              "Approved via Governance Dashboard"
                            );
                            return `Approved campaign ${c.campaign_code}.`;
                          })
                        }
                      >
                        Approve Campaign
                      </Button>
                    )}
                    {c.status === "APPROVED" && (
                      <Button
                        size="sm"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`act-c-${c.id}`, async () => {
                            const act = await activateGrowthCampaign(auth, c.id);
                            return `Activated ${act.campaign_code} (DPDP consent enforced; spent ₹${act.spent_inr}).`;
                          })
                        }
                      >
                        Activate (Consent-Gated Simulator)
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* TAB 5: Finance & Fraud Sentinel */}
      {activeTab === "finance" && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold">
              Deterministic Reconciliation &amp; RISK_FLAGGED Queue
            </h2>
            <Button
              size="sm"
              disabled={busy !== null}
              onClick={() =>
                void execAction("run-rec", async () => {
                  const b = await runFinanceReconciliation(auth, 30);
                  return `Reconciliation ${b.batch_number}: ${b.status} (${b.matched_records} matched, ${b.unmatched_records} unmatched, discrepancy ₹${b.total_discrepancy_inr}).`;
                })
              }
            >
              Run Finance Reconciliation &amp; Risk Scan
            </Button>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-3">
              {reconciliations.map((b) => (
                <Card key={b.id}>
                  <CardContent className="pt-4 text-xs space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold">
                        {b.batch_number}
                      </span>
                      <Badge
                        variant={
                          b.status === "DISCREPANCY_FOUND"
                            ? "destructive"
                            : "default"
                        }
                      >
                        {b.status}
                      </Badge>
                    </div>
                    <p className="text-muted-foreground">
                      Orders: {b.total_orders} • Payments:{" "}
                      {b.total_captured_payments} • Refunds: {b.total_refunds} •
                      Matched: {b.matched_records} • Unmatched:{" "}
                      {b.unmatched_records} • Discrepancy: ₹
                      {b.total_discrepancy_inr}
                    </p>
                  </CardContent>
                </Card>
              ))}
            </div>

            <div className="space-y-3">
              {filteredFindings.map((f) => (
                <Card key={f.id}>
                  <CardContent className="pt-4 text-xs space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <Badge variant={sevBadge(f.severity)}>{f.label}</Badge>
                        <span className="font-mono font-semibold">
                          {f.finding_number}
                        </span>
                      </div>
                      <Badge variant="outline">{f.review_status}</Badge>
                    </div>
                    <p className="font-medium">
                      {f.rule_id} ({f.entity_type}: {f.entity_id.slice(0, 12)})
                    </p>
                    <p className="text-muted-foreground">{f.recommended_action}</p>
                    {f.review_status === "PENDING_REVIEW" && (
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null}
                          onClick={() =>
                            void execAction(`clr-${f.id}`, async () => {
                              await reviewRiskFinding(auth, f.id, {
                                review_status: "CLEARED",
                                review_notes: "Verified legitimate via Finance Desk",
                              });
                              return `Cleared ${f.finding_number}.`;
                            })
                          }
                        >
                          Mark Cleared
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy !== null}
                          onClick={() =>
                            void execAction(`esc-${f.id}`, async () => {
                              await reviewRiskFinding(auth, f.id, {
                                review_status: "ESCALATED",
                                review_notes: "Escalated for deep investigation",
                              });
                              return `Escalated ${f.finding_number}.`;
                            })
                          }
                        >
                          Escalate Risk
                        </Button>
                      </div>
                    )}
                  </CardContent>
                </Card>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 6: Unified Human Approvals */}
      {activeTab === "approvals" && (
        <div className="space-y-3">
          {approvals.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              No operations approvals recorded.
            </p>
          ) : (
            approvals.map((a) => (
              <Card key={a.id}>
                <CardContent className="pt-4 text-xs space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge variant={sevBadge(a.risk_level)}>{a.risk_level}</Badge>
                      <span className="font-mono font-semibold">
                        {a.approval_number}
                      </span>
                      <span className="font-semibold">{a.title}</span>
                    </div>
                    <Badge variant="outline">{a.status}</Badge>
                  </div>
                  <p className="text-muted-foreground">
                    Agent: {a.agent_name} • {a.summary}
                    {a.estimated_financial_impact_inr
                      ? ` • Est Financial Impact: ₹${a.estimated_financial_impact_inr}`
                      : ""}
                  </p>
                  {a.status === "PENDING" && (
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`apr-ok-${a.id}`, async () => {
                            await decideOpsApproval(
                              auth,
                              a.id,
                              "approve",
                              "Approved in Operations Governance UI"
                            );
                            return `Approved ${a.approval_number}.`;
                          })
                        }
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        onClick={() =>
                          void execAction(`apr-no-${a.id}`, async () => {
                            await decideOpsApproval(
                              auth,
                              a.id,
                              "reject",
                              "Rejected in Operations Governance UI"
                            );
                            return `Rejected ${a.approval_number}.`;
                          })
                        }
                      >
                        Reject
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>
            ))
          )}
        </div>
      )}
    </main>
  );
}
