# Self-Healing SRE & DevOps Agent

## 1. Telemetry & Monitoring

`SreDevOpsAgentService` (`backend/app/modules/autonomous_ops/sre_agent.py`) monitors:
- Live HTTP request volume, rolling 5xx error counts/rate, and p95 latency via `RuntimeMetricsCollector` wired into `RequestContextMiddleware`.
- Live PostgreSQL (`SELECT 1`) and Redis connectivity.
- Failed `PaymentWebhook` records, failed `CatalogImportJob` records, and failed/timed-out `AgentExecution` records.
- LLM fallback/failure counts and external adapter timeout counts.
- Clearly labelled local failure simulator (`POST /api/v1/ops/sre/simulate-failure`) supporting `HTTP_5XX_SPIKE`, `LLM_PROVIDER_FAILURE`, `WEBHOOK_FAILURE`, `CATALOG_INGESTION_FAILURE`, `ADAPTER_TIMEOUT`, and `REDIS_DEGRADED`.

## 2. Incident Lifecycle & Severity Classification

- Severity levels: `P1` (critical outage / >= 5 5xx errors), `P2` (major degradation / Redis or webhook failure / LLM failure), `P3` (limited failure / catalog or optional adapter timeout), `P4` (informational).
- States: `OPEN → ACKNOWLEDGED → MITIGATING → RESOLVED`.
- Each incident persists an append-only `timeline_json`, `metrics_snapshot_json`, `probable_root_cause`, and `recommended_actions_json`.

## 3. Deterministic Safe vs Approval-Gated Remediation

| Action | Risk Level | Execution Policy |
|---|---|---|
| `RETRY_TRANSIENT_JOBS` | `SAFE` | Auto-executable; requeues failed `CatalogImportJob` rows |
| `REQUEUE_FAILED_EVENTS` | `SAFE` | Auto-executable; flags recoverable events & clears simulated fault |
| `DISABLE_UNHEALTHY_OPTIONAL_INTEGRATION` | `SAFE` | Auto-executable; disables optional integration (e.g., Typesense) |
| `ACTIVATE_FALLBACK_PROVIDER` | `SAFE` | Auto-executable; activates configured fallback provider |
| `RAISE_OPERATIONAL_ALERT` | `SAFE` | Auto-executable; emits `SRE_OPERATIONAL_ALERT` `SystemEvent` |
| `RECOMMEND_SERVICE_RESTART` | `HIGH_IMPACT` | Blocked until human approval in `operations_approvals` |
| `RECOMMEND_DEPLOYMENT_ROLLBACK` | `DESTRUCTIVE` | Blocked until human approval in `operations_approvals` |
| `PURGE_DEAD_LETTER_QUEUE` | `DESTRUCTIVE` | Blocked until human approval in `operations_approvals` |

**Hard Safety Prohibitions**:
- Any action containing shell, bash, exec, SQL, drop-table, or migration/alembic keywords is rejected immediately with `422 FORBIDDEN_REMEDIATION_ACTION`.
- Global kill switch (`POST /api/v1/ops/kill-switch`) and per-agent pause (`POST /api/v1/ops/agents/sre_devops_agent/pause`) immediately block autonomous runs with `423 Locked`.
- Local simulator demonstrations do not constitute a production MTTR SLA.
