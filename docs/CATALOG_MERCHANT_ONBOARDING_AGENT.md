# AI Catalog & Merchant Onboarding Agent

## 1. Merchant Onboarding State Machine

Endpoint: `POST /api/v1/ops/merchants/{merchant_id}/onboard`, `GET /api/v1/ops/merchants/{merchant_id}/onboarding`

States: `PENDING → VALIDATING → APPROVED / REJECTED / NEEDS_REVIEW → ACTIVE`

Validation checks:
1. Legal business name and valid support email format.
2. Indian GSTIN format (`^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$`).
3. Business category classification and integration protocol capability (`ONDC`, `SHOPIFY`, `WOOCOMMERCE`, `DIRECT_D2C`, `DEMO_MERCHANT`).
4. Feed endpoint HTTPS validation when `feed_format='API'`.

Any merchant failing validation transitions to `NEEDS_REVIEW` (never auto-activated) and creates an `OperationsApproval` entry requiring `CATALOG_OPS` or `OPS_ADMIN` approval before activation.

## 2. Catalog Intelligence, Normalization & Compliance

Endpoint: `POST /api/v1/ops/catalog/analyze`, `GET /api/v1/ops/catalog/reports`

Reuses Step 4's `CatalogIngestionService` and normalizers (`normalize_brand`, `normalize_size`, `normalize_color`, `normalize_slug`, `parse_inr_decimal`):
- Supports both **CSV** and **JSON** feeds.
- Detects missing required fields, negative inventory, `selling_price > mrp`, malformed image URLs, and missing attribute payloads.
- Detects duplicate SKUs both within the feed and against existing PostgreSQL `product_variants`.
- **Compliance & Risk Controls**:
  - Flags prohibited/restricted categories (`weapons`, `narcotics`, `tobacco`, `prescription-drugs`, etc.).
  - Flags suspected counterfeit signals (`first copy`, `master copy`, `replica`, or extreme >= 65% discount on premium brands).
  - Flags price anomalies exceeding configurable `Settings.catalog_price_anomaly_threshold_pct` (default **30%**).
- **Zero Auto-Publishing of Flagged Items**: Only clean accepted rows are passed to Step 4's `CatalogIngestionService.import_csv(...)`. Flagged items are routed to `operations_approvals` (`CATALOG_COMPLIANCE_REVIEW`) and excluded from catalog ingestion.
- Persists `CatalogQualityReport` with quality score (`0–100`), normalization log, and detailed findings.
