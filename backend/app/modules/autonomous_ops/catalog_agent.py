from __future__ import annotations

import csv
import io
import re
import time
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.autonomous_ops.models import CatalogQualityReport, MerchantOnboardingJob
from app.domains.autonomous_ops.schemas import (
    CatalogAnalyzeRequest,
    CatalogQualityReportRead,
    CatalogReportListResponse,
    MerchantOnboardingJobRead,
    MerchantOnboardRequest,
)
from app.domains.catalog.models import ProductPrice, ProductVariant
from app.domains.merchants.models import Merchant
from app.modules.autonomous_ops.framework import AutonomousOpsFramework, OpsAgentRunResult
from app.modules.hybrid_catalog_search.ingestion import (
    CatalogIngestionService,
    normalize_brand,
    normalize_color,
    normalize_size,
    normalize_slug,
    parse_inr_decimal,
)

GSTIN_REGEX = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
IMAGE_URL_REGEX = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)

PROHIBITED_CATEGORIES_AND_TERMS = (
    "weapons",
    "firearm",
    "ammunition",
    "narcotics",
    "prescription-drugs",
    "tobacco",
    "vape",
    "explosives",
    "ivory",
)

COUNTERFEIT_SIGNALS = (
    "first copy",
    "master copy",
    "aaa copy",
    "replica",
    "knockoff",
    "fake ",
    "superclone",
)

PREMIUM_BRANDS = {"nike", "adidas", "sony", "apple", "samsung", "puma", "oneplus", "levi's"}


class CatalogMerchantOnboardingAgentService:
    """AI Catalog & Merchant Onboarding Agent integrated with Step 4 ingestion."""

    def __init__(
        self,
        framework: AutonomousOpsFramework,
        ingestion_service: CatalogIngestionService,
    ) -> None:
        self._framework = framework
        self._ingestion = ingestion_service

    # ------------------------------------------------------------------
    # Merchant Onboarding State Machine
    # PENDING -> VALIDATING -> APPROVED / REJECTED / NEEDS_REVIEW -> ACTIVE
    # ------------------------------------------------------------------

    async def onboard_merchant(
        self,
        session: AsyncSession,
        merchant_id: uuid.UUID,
        req: MerchantOnboardRequest,
        *,
        actor_id: str,
    ) -> MerchantOnboardingJobRead:
        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(MerchantOnboardingJob).where(
                        MerchantOnboardingJob.idempotency_key == req.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return MerchantOnboardingJobRead.model_validate(existing)

        merchant = (
            await session.execute(
                select(Merchant).where(Merchant.id == merchant_id, Merchant.deleted_at.is_(None))
            )
        ).scalar_one_or_none()
        if merchant is None:
            raise AppError(
                f"Merchant {merchant_id} not found.",
                error_code="MERCHANT_NOT_FOUND",
                status_code=404,
            )

        job = MerchantOnboardingJob(
            merchant_id=merchant.id,
            status="VALIDATING",
            business_category=req.business_category or self._classify_merchant_category(merchant),
            integration_type=merchant.integration_type,
            idempotency_key=req.idempotency_key,
        )
        session.add(job)
        await session.flush()

        checks: dict[str, Any] = {}
        issues: list[dict[str, Any]] = []

        # 1. Legal name & contact validation
        legal_ok = bool(merchant.legal_name and len(merchant.legal_name.strip()) >= 3)
        checks["legal_name_valid"] = legal_ok
        if not legal_ok:
            issues.append(
                {
                    "code": "INVALID_LEGAL_NAME",
                    "severity": "HIGH",
                    "message": "Missing or short legal name.",
                }
            )

        email_ok = bool(merchant.support_email and EMAIL_REGEX.match(merchant.support_email))
        checks["support_email_valid"] = email_ok
        if not email_ok:
            issues.append(
                {
                    "code": "INVALID_SUPPORT_EMAIL",
                    "severity": "HIGH",
                    "message": "Invalid support email.",
                }
            )

        # 2. Indian GSTIN validation
        gstin_ok = bool(merchant.gstin and GSTIN_REGEX.match(merchant.gstin.strip().upper()))
        checks["gstin_valid"] = gstin_ok
        if not gstin_ok:
            issues.append(
                {
                    "code": "INVALID_OR_MISSING_GSTIN",
                    "severity": "HIGH",
                    "message": (
                        f"Merchant GSTIN '{merchant.gstin or ''}' "
                        "failed Indian GSTIN format validation."
                    ),
                }
            )

        # 3. Integration & feed endpoint validation
        feed_ok = True
        if req.feed_format == "API" and not (
            req.endpoint_url and IMAGE_URL_REGEX.match(req.endpoint_url)
        ):
            feed_ok = False
            issues.append(
                {
                    "code": "INVALID_API_FEED_ENDPOINT",
                    "severity": "HIGH",
                    "message": "API integration requires a valid HTTPS endpoint URL.",
                }
            )
        checks["integration_config_valid"] = feed_ok
        checks["integration_capabilities"] = {
            "protocol": merchant.integration_type,
            "feed_format": req.feed_format,
            "supports_realtime_inventory": merchant.integration_type
            in {"ONDC", "SHOPIFY", "DIRECT_D2C"},
        }

        now = utc_now()
        job.validation_checks_json = checks
        job.issues_json = issues

        if issues:
            # Never auto-activate merchants that fail required validation
            job.status = "NEEDS_REVIEW"
            approval = await self._framework.create_approval(
                session,
                agent_name="catalog_merchant_onboarding_agent",
                action_type="MERCHANT_ONBOARDING_REVIEW",
                resource_type="MERCHANT_ONBOARDING_JOB",
                resource_id=str(job.id),
                title=f"Merchant Onboarding Review: {merchant.name}",
                summary=f"Merchant '{merchant.name}' failed {len(issues)} validation check(s).",
                risk_level="HIGH",
                requested_by=actor_id,
                payload={"merchant_id": str(merchant.id), "issues": issues},
            )
            job.approval_id = approval.id
        else:
            job.status = "ACTIVE" if req.auto_activate_if_valid else "APPROVED"
            job.reviewed_by = "catalog_merchant_onboarding_agent"
            job.reviewed_at = now
            if job.status == "ACTIVE":
                job.activated_at = now
                merchant.status = "ACTIVE"
                merchant.is_verified = True

        await self._framework.write_audit(
            session,
            actor_type="AGENT",
            actor_id=actor_id,
            action=f"MERCHANT_ONBOARDING_{job.status}",
            resource_type="MERCHANT_ONBOARDING_JOB",
            resource_id=str(job.id),
            after_state={
                "merchant_id": str(merchant.id),
                "status": job.status,
                "issues_count": len(issues),
            },
        )
        await session.commit()
        await session.refresh(job)
        return MerchantOnboardingJobRead.model_validate(job)

    async def get_merchant_onboarding(
        self, session: AsyncSession, merchant_id: uuid.UUID
    ) -> list[MerchantOnboardingJobRead]:
        rows = list(
            (
                await session.execute(
                    select(MerchantOnboardingJob)
                    .where(MerchantOnboardingJob.merchant_id == merchant_id)
                    .order_by(MerchantOnboardingJob.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [MerchantOnboardingJobRead.model_validate(r) for r in rows]

    def _classify_merchant_category(self, merchant: Merchant) -> str:
        low = f"{merchant.name} {merchant.legal_name}".lower()
        if any(k in low for k in ("electron", "tech", "mobile", "gadget")):
            return "Electronics"
        if any(k in low for k in ("style", "fashion", "apparel", "wear", "shoe")):
            return "Fashion & Footwear"
        if any(k in low for k in ("mart", "grocery", "home", "kitchen")):
            return "Home & Multi-Category Retail"
        return "General Retail"

    # ------------------------------------------------------------------
    # Catalog Intelligence, Normalization, Compliance & Step 4 Ingestion
    # ------------------------------------------------------------------

    async def analyze_and_onboard_catalog(
        self,
        session: AsyncSession,
        req: CatalogAnalyzeRequest,
        *,
        actor_id: str,
    ) -> CatalogQualityReportRead:
        if req.idempotency_key:
            existing = (
                await session.execute(
                    select(CatalogQualityReport).where(
                        CatalogQualityReport.idempotency_key == req.idempotency_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return CatalogQualityReportRead.model_validate(existing)

        merchant = (
            await session.execute(
                select(Merchant).where(
                    Merchant.id == req.merchant_id, Merchant.deleted_at.is_(None)
                )
            )
        ).scalar_one_or_none()
        if merchant is None:
            raise AppError(
                f"Merchant {req.merchant_id} not found.",
                error_code="MERCHANT_NOT_FOUND",
                status_code=404,
            )

        started = time.perf_counter()
        raw_rows: list[dict[str, Any]] = []
        if req.source_type == "CSV":
            if not req.csv_content or not req.csv_content.strip():
                raise AppError(
                    "csv_content is required when source_type='CSV'.",
                    error_code="EMPTY_CATALOG_FEED",
                    status_code=422,
                )
            reader = csv.DictReader(io.StringIO(req.csv_content.strip()))
            raw_rows = [dict(r) for r in reader]
        else:
            if not req.json_records:
                raise AppError(
                    "json_records is required when source_type='JSON'.",
                    error_code="EMPTY_CATALOG_FEED",
                    status_code=422,
                )
            raw_rows = [dict(r) for r in req.json_records]

        threshold_pct = req.price_anomaly_threshold_pct or Decimal(
            str(get_settings().catalog_price_anomaly_threshold_pct)
        )

        # Load existing SKUs & reference prices for duplicate + anomaly detection
        existing_variants = list(
            (await session.execute(select(ProductVariant.sku, ProductVariant.id))).all()
        )
        existing_sku_to_vid = {row[0].upper(): row[1] for row in existing_variants}

        existing_prices = list(
            (
                await session.execute(
                    select(ProductPrice.product_variant_id, ProductPrice.selling_price)
                )
            ).all()
        )
        vid_to_price: dict[uuid.UUID, Decimal] = {}
        for vid, sp in existing_prices:
            vid_to_price[vid] = sp

        seen_skus_in_feed: set[str] = set()
        accepted_rows: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []
        norm_log: list[dict[str, Any]] = []

        rejected_count = 0
        duplicate_count = 0
        review_count = 0
        price_anomaly_count = 0
        missing_attr_count = 0
        prohibited_count = 0
        counterfeit_count = 0

        for idx, row in enumerate(raw_rows, start=1):
            raw_name = str(row.get("product_name") or "").strip()
            raw_slug = str(row.get("product_slug") or raw_name).strip()
            raw_brand = str(row.get("brand") or "").strip()
            raw_cat = str(row.get("category_slug") or "").strip()
            raw_sku = str(row.get("sku") or "").strip().upper()
            raw_variant = str(row.get("variant_name") or "").strip()
            raw_image = str(row.get("image_url") or "").strip()
            raw_desc = str(row.get("description") or "").strip()

            # Required fields check
            missing_fields = [
                f
                for f, v in (
                    ("product_name", raw_name),
                    ("brand", raw_brand),
                    ("category_slug", raw_cat),
                    ("sku", raw_sku),
                    ("variant_name", raw_variant),
                )
                if not v
            ]
            if missing_fields:
                rejected_count += 1
                missing_attr_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku or None,
                        "type": "MISSING_REQUIRED_FIELDS",
                        "action": "REJECTED",
                        "details": f"Missing fields: {', '.join(missing_fields)}",
                    }
                )
                continue

            # Parse prices & inventory
            try:
                mrp = parse_inr_decimal(row.get("mrp_inr"))
                selling = parse_inr_decimal(row.get("selling_price_inr"))
                stock = int(str(row.get("stock_quantity", "0")).strip())
            except Exception as exc:
                rejected_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "INVALID_NUMERIC_VALUES",
                        "action": "REJECTED",
                        "details": str(exc),
                    }
                )
                continue

            if stock < 0 or mrp <= Decimal("0") or selling <= Decimal("0") or selling > mrp:
                rejected_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "INVENTORY_OR_PRICE_INVALID",
                        "action": "REJECTED",
                        "details": f"Invalid stock={stock}, mrp={mrp}, selling={selling}.",
                    }
                )
                continue

            # Normalization
            norm_title = " ".join(raw_name.split())
            norm_brand_val = normalize_brand(raw_brand)
            norm_cat_slug = normalize_slug(raw_cat)
            norm_prod_slug = normalize_slug(raw_slug)
            norm_sz = normalize_size(str(row.get("size") or "") or None, norm_cat_slug)
            norm_col = normalize_color(str(row.get("color") or "") or None)

            if norm_brand_val != raw_brand or norm_cat_slug != raw_cat or norm_title != raw_name:
                norm_log.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "brand": {"from": raw_brand, "to": norm_brand_val},
                        "category_slug": {"from": raw_cat, "to": norm_cat_slug},
                        "size": norm_sz,
                        "color": norm_col,
                    }
                )

            # Non-blocking missing attributes & invalid image URL warnings
            if not raw_image:
                missing_attr_count += 1
            elif not IMAGE_URL_REGEX.match(raw_image):
                missing_attr_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "INVALID_IMAGE_URL",
                        "action": "FLAGGED_WARNING",
                        "details": f"Malformed image URL '{raw_image}' stripped.",
                    }
                )
                raw_image = ""

            if not str(row.get("attributes") or "").strip():
                missing_attr_count += 1

            # Duplicate check
            is_dup_in_feed = raw_sku in seen_skus_in_feed
            is_dup_in_db = raw_sku in existing_sku_to_vid
            if is_dup_in_feed:
                duplicate_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "DUPLICATE_IN_FEED",
                        "action": "SKIPPED_DUPLICATE",
                        "details": f"SKU '{raw_sku}' appeared multiple times in the same feed.",
                    }
                )
                continue
            seen_skus_in_feed.add(raw_sku)
            if is_dup_in_db:
                duplicate_count += 1
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "EXISTING_CATALOG_DUPLICATE",
                        "action": "UPSERT_CANDIDATE",
                        "details": f"SKU '{raw_sku}' already exists in PostgreSQL catalog.",
                    }
                )

            # Compliance & Risk Controls (NEVER publish flagged items automatically!)
            combined_text = f"{norm_title} {norm_cat_slug} {raw_desc}".lower()
            flagged = False

            if any(term in combined_text for term in PROHIBITED_CATEGORIES_AND_TERMS):
                prohibited_count += 1
                review_count += 1
                flagged = True
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "PROHIBITED_CATEGORY",
                        "action": "COMPLIANCE_REVIEW_QUEUE",
                        "details": f"Listing '{norm_title}' matched restricted/prohibited policy.",
                    }
                )

            if not flagged and any(sig in combined_text for sig in COUNTERFEIT_SIGNALS):
                counterfeit_count += 1
                review_count += 1
                flagged = True
                findings.append(
                    {
                        "row": idx,
                        "sku": raw_sku,
                        "type": "SUSPECTED_COUNTERFEIT",
                        "action": "COMPLIANCE_REVIEW_QUEUE",
                        "details": f"Listing '{norm_title}' matched counterfeit metadata keywords.",
                    }
                )

            # Price anomaly detection (> configurable threshold %, default 30%)
            if not flagged:
                anomaly_reason: str | None = None
                if is_dup_in_db:
                    ref_vid = existing_sku_to_vid[raw_sku]
                    ref_price = vid_to_price.get(ref_vid)
                    if ref_price and ref_price > Decimal("0"):
                        dev_pct = (abs(selling - ref_price) / ref_price) * Decimal("100")
                        if dev_pct > threshold_pct:
                            anomaly_reason = (
                                f"Price ₹{selling} deviates {dev_pct:.1f}% from existing "
                                f"catalog price ₹{ref_price} (limit {threshold_pct}%)."
                            )
                if anomaly_reason is None and mrp > Decimal("0"):
                    discount_pct = ((mrp - selling) / mrp) * Decimal("100")
                    if (
                        discount_pct > threshold_pct
                        and norm_brand_val.lower() in PREMIUM_BRANDS
                        and discount_pct >= Decimal("65")
                    ):
                        anomaly_reason = (
                            f"Suspected counterfeit/anomalous {discount_pct:.1f}% discount on "
                            f"premium brand '{norm_brand_val}' (MRP ₹{mrp}, Selling ₹{selling})."
                        )
                        counterfeit_count += 1
                    elif discount_pct > (threshold_pct * Decimal("2")):
                        anomaly_reason = (
                            f"Extreme price discount of {discount_pct:.1f}% exceeds safe anomaly "
                            f"band (MRP ₹{mrp}, Selling ₹{selling})."
                        )

                if anomaly_reason:
                    price_anomaly_count += 1
                    review_count += 1
                    flagged = True
                    findings.append(
                        {
                            "row": idx,
                            "sku": raw_sku,
                            "type": "PRICE_ANOMALY",
                            "action": "COMPLIANCE_REVIEW_QUEUE",
                            "details": anomaly_reason,
                        }
                    )

            if flagged:
                continue

            accepted_rows.append(
                {
                    "product_slug": norm_prod_slug,
                    "product_name": norm_title,
                    "brand": norm_brand_val,
                    "category_slug": norm_cat_slug,
                    "sku": raw_sku,
                    "variant_name": raw_variant,
                    "size": norm_sz or "",
                    "color": norm_col or "",
                    "mrp_inr": str(mrp),
                    "selling_price_inr": str(selling),
                    "stock_quantity": str(stock),
                    "gst_rate_pct": str(row.get("gst_rate_pct") or "18.00"),
                    "hsn_code": str(row.get("hsn_code") or ""),
                    "short_description": str(row.get("short_description") or norm_title),
                    "description": raw_desc or norm_title,
                    "image_url": raw_image,
                    "attributes": str(row.get("attributes") or "{}"),
                }
            )

        # Ingest ONLY clean accepted rows via existing Step 4 CatalogIngestionService
        import_job_id: uuid.UUID | None = None
        if req.ingest_accepted and accepted_rows:
            buf = io.StringIO()
            fieldnames = list(accepted_rows[0].keys())
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(accepted_rows)
            import_res = await self._ingestion.import_csv(
                session,
                merchant_id=merchant.id,
                csv_content=buf.getvalue(),
                source_uri=f"ops_catalog_agent:{req.source_type}",
            )
            import_job_id = import_res.job_id

        total = len(raw_rows)
        clean_ratio = Decimal(len(accepted_rows)) / Decimal(max(total, 1))
        penalty = Decimal(prohibited_count * 15 + counterfeit_count * 15 + price_anomaly_count * 10)
        score = max(
            Decimal("0.00"), min(Decimal("100.00"), (clean_ratio * Decimal("100")) - penalty)
        )
        score = score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        duration_ms = int((time.perf_counter() - started) * 1000)
        report = CatalogQualityReport(
            merchant_id=merchant.id,
            import_job_id=import_job_id,
            source_type=req.source_type,
            total_records=total,
            accepted_products=len(accepted_rows),
            rejected_products=rejected_count,
            duplicate_products=duplicate_count,
            review_required_products=review_count,
            price_anomalies=price_anomaly_count,
            missing_attributes=missing_attr_count,
            prohibited_flagged=prohibited_count,
            counterfeit_flagged=counterfeit_count,
            quality_score=score,
            processing_duration_ms=duration_ms,
            findings_json=findings,
            normalization_log_json=norm_log,
            idempotency_key=req.idempotency_key,
        )
        session.add(report)
        await session.flush()

        # Queue human compliance approval whenever flagged items exist
        if review_count > 0:
            await self._framework.create_approval(
                session,
                agent_name="catalog_merchant_onboarding_agent",
                action_type="CATALOG_COMPLIANCE_REVIEW",
                resource_type="CATALOG_QUALITY_REPORT",
                resource_id=str(report.id),
                title=f"Catalog Compliance Queue ({review_count} flagged item(s))",
                summary=(
                    f"Merchant {merchant.name}: {prohibited_count} prohibited, "
                    f"{counterfeit_count} suspected counterfeit, "
                    f"{price_anomaly_count} price anomalies."
                ),
                risk_level="HIGH",
                requested_by=actor_id,
                payload={"report_id": str(report.id), "findings": findings[:20]},
            )

        await self._framework.write_audit(
            session,
            actor_type="AGENT",
            actor_id=actor_id,
            action="CATALOG_QUALITY_ANALYZED",
            resource_type="CATALOG_QUALITY_REPORT",
            resource_id=str(report.id),
            after_state={
                "total_records": total,
                "accepted": len(accepted_rows),
                "review_required": review_count,
                "quality_score": str(score),
            },
        )
        await session.commit()
        await session.refresh(report)
        return CatalogQualityReportRead.model_validate(report)

    async def list_reports(
        self,
        session: AsyncSession,
        *,
        merchant_id: uuid.UUID | None = None,
        limit: int = 30,
    ) -> CatalogReportListResponse:
        stmt = (
            select(CatalogQualityReport)
            .order_by(CatalogQualityReport.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
        if merchant_id:
            stmt = stmt.where(CatalogQualityReport.merchant_id == merchant_id)
        rows = list((await session.execute(stmt)).scalars().all())
        return CatalogReportListResponse(
            total=len(rows),
            reports=[CatalogQualityReportRead.model_validate(r) for r in rows],
        )

    async def run_scheduled_audit(
        self, session: AsyncSession, *, actor_id: str
    ) -> OpsAgentRunResult:
        """Scheduled audit inspecting pending merchant onboarding jobs and catalog quality."""
        pending_jobs = int(
            (
                await session.execute(
                    select(func.count(MerchantOnboardingJob.id)).where(
                        MerchantOnboardingJob.status.in_(("PENDING", "NEEDS_REVIEW"))
                    )
                )
            ).scalar_one()
            or 0
        )
        recent_reports = int(
            (await session.execute(select(func.count(CatalogQualityReport.id)))).scalar_one() or 0
        )
        return OpsAgentRunResult(
            summary=(
                f"Catalog & onboarding sweep completed: {pending_jobs} merchant job(s) pending "
                f"review, {recent_reports} quality report(s) recorded."
            ),
            tool_calls=[
                {
                    "tool_name": "ops_audit_catalog_queue",
                    "input": {},
                    "output": {"pending_merchant_jobs": pending_jobs, "reports": recent_reports},
                    "status": "SUCCESS",
                    "duration_ms": 4,
                }
            ],
            simulated=False,
            output_payload={"pending_merchant_jobs": pending_jobs, "reports": recent_reports},
        )
