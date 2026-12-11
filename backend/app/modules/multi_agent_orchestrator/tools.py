from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError
from app.db.base import utc_now
from app.domains.autonomous_ops.schemas import (
    CatalogReportListResponse,
    FraudRiskFindingListResponse,
    GrowthCampaignListResponse,
    GrowthInsightsResponse,
    IncidentListResponse,
    OpsApprovalListResponse,
    ReconciliationBatchListResponse,
)
from app.domains.cart.repository import CartRepository
from app.domains.cart.schemas import CartCreateRequest, CartItemAddRequest, CartResponse
from app.domains.catalog.models import Product, ProductVariant
from app.domains.checkout.schemas import (
    CheckoutCreateRequest,
    CheckoutSessionResponse,
    CheckoutValidateRequest,
    CheckoutValidationResponse,
    SandboxPaymentSummary,
)
from app.domains.merchants.models import Merchant
from app.domains.operations.models import SupportTicket
from app.domains.orders.models import Order, RefundRequest, Return
from app.domains.orders.repository import OrderRepository
from app.domains.orders.schemas import OrderResponse
from app.domains.post_purchase.schemas import (
    CancellationEligibilityResponse,
    CancelOrderRequest,
    CreateGrievanceRequest,
    CreateReturnRequest,
    GrievanceCategory,
    GrievanceListResponse,
    GrievanceRead,
    OrderTrackingResponse,
    RefundRead,
    ReturnEligibilityResponse,
    ReturnRead,
    ReturnReasonCode,
)
from app.domains.users.repository import UserRepository
from app.domains.users.schemas import UserPreferenceUpdateRequest
from app.modules.autonomous_ops.catalog_agent import CatalogMerchantOnboardingAgentService
from app.modules.autonomous_ops.finance_agent import FinanceFraudSentinelService
from app.modules.autonomous_ops.framework import AutonomousOpsFramework
from app.modules.autonomous_ops.growth_agent import GrowthMarginAgentService
from app.modules.autonomous_ops.metrics import get_runtime_metrics
from app.modules.autonomous_ops.sre_agent import SreDevOpsAgentService
from app.modules.guardrail_cart_ledger.checkout_service import CheckoutExecutionService
from app.modules.guardrail_cart_ledger.checkout_validator import CheckoutValidationEngine
from app.modules.guardrail_cart_ledger.coupon_optimizer import CouponOptimizationResult
from app.modules.hybrid_catalog_search.embeddings import (
    EmbeddingProvider,
    normalize_product_comparison_fields,
)
from app.modules.hybrid_catalog_search.search_engine import HybridSearchEngine
from app.modules.hybrid_catalog_search.typesense_client import TypesenseSearchAdapter
from app.modules.indic_voice_multimodal.media_security import validate_and_sanitize_image
from app.modules.indic_voice_multimodal.pipeline import (
    VoiceMultimodalPipelineService,
    decode_base64_payload,
)
from app.modules.indic_voice_multimodal.providers import LocalDemoVisionAdapter, VisualAttributes
from app.modules.indic_voice_multimodal.voice_schemas import VisualSearchResponse
from app.modules.ondc_beckn.beckn_schemas import (
    OndcNetworkHealthResponse,
    OndcSearchRequest,
    OndcSearchResponse,
    OndcTransactionDetailResponse,
)
from app.modules.ondc_beckn.service import OndcBuyerAppService
from app.modules.payment_settlement.sandbox_adapter import LocalSandboxPaymentAdapter
from app.modules.post_purchase.service import PostPurchaseService
from app.modules.watchdog.schemas import (
    ProductPriceHistoryResponse,
    WatchdogRecommendationResponse,
    WatchRuleCreateRequest,
    WatchRuleRead,
)
from app.modules.watchdog.service import PriceRestockWatchdogService

_DEFAULT_SEARCH_ENGINE: HybridSearchEngine | None = None
_DEFAULT_CHECKOUT_SERVICE: CheckoutExecutionService | None = None
_DEFAULT_POST_PURCHASE_SERVICE: PostPurchaseService | None = None


def _resolve_post_purchase_service(
    post_purchase_service: PostPurchaseService | None = None,
) -> PostPurchaseService:
    global _DEFAULT_POST_PURCHASE_SERVICE
    if post_purchase_service is not None:
        return post_purchase_service
    if _DEFAULT_POST_PURCHASE_SERVICE is None:
        _DEFAULT_POST_PURCHASE_SERVICE = PostPurchaseService()
    return _DEFAULT_POST_PURCHASE_SERVICE


def _resolve_checkout_service(
    checkout_service: CheckoutExecutionService | None = None,
) -> CheckoutExecutionService:
    global _DEFAULT_CHECKOUT_SERVICE
    if checkout_service is not None:
        return checkout_service
    if _DEFAULT_CHECKOUT_SERVICE is None:
        _DEFAULT_CHECKOUT_SERVICE = CheckoutExecutionService(
            settings=Settings(),
            validator=CheckoutValidationEngine(),
            payment_adapter=LocalSandboxPaymentAdapter(),
        )
    return _DEFAULT_CHECKOUT_SERVICE


def _resolve_search_engine(
    search_engine: HybridSearchEngine | None = None,
) -> HybridSearchEngine:
    global _DEFAULT_SEARCH_ENGINE
    if search_engine is not None:
        return search_engine
    if _DEFAULT_SEARCH_ENGINE is None:
        settings = Settings()
        _DEFAULT_SEARCH_ENGINE = HybridSearchEngine(
            embedding_provider=EmbeddingProvider(settings),
            typesense_adapter=TypesenseSearchAdapter(settings),
        )
    return _DEFAULT_SEARCH_ENGINE


# ---------------------------------------------------------------------------
# Pydantic Tool Input & Output Schemas (LLM-independent, MCP-ready)
# ---------------------------------------------------------------------------


class SearchCatalogInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(default=None, max_length=300)
    category: str | None = Field(default=None, max_length=100)
    brand: str | None = Field(default=None, max_length=100)
    size: str | None = Field(default=None, max_length=40)
    min_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    max_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    preferred_brands: list[str] = Field(default_factory=list)
    limit: int = Field(default=5, ge=1, le=10)


class ProductOfferSummary(BaseModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str
    merchant_integration_type: str
    slug: str
    name: str
    brand: str
    category: str
    sku: str
    variant_name: str
    size: str | None = None
    color: str | None = None
    currency: str = "INR"
    mrp: Decimal
    selling_price: Decimal
    discount_pct: Decimal
    gst_rate_pct: Decimal
    available_quantity: int
    average_rating: Decimal
    review_count: int
    image_url: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    normalized_attributes: dict[str, str] = Field(default_factory=dict)
    relevance_score: float = 0.0
    relevance_signals: dict[str, Any] = Field(default_factory=dict)


class SearchCatalogOutput(BaseModel):
    query: str | None
    applied_filters: dict[str, Any]
    total_matches: int
    products: list[ProductOfferSummary]
    search_metadata: dict[str, Any] = Field(default_factory=dict)


class CompareProductsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_ids: list[uuid.UUID] = Field(default_factory=list)
    product_names: list[str] = Field(default_factory=list)
    max_items: int = Field(default=3, ge=2, le=3)


class ComparedProductItem(BaseModel):
    product_id: uuid.UUID
    name: str
    brand: str
    category: str
    best_price_inr: Decimal
    highest_price_inr: Decimal
    mrp_inr: Decimal
    best_merchant_name: str
    average_rating: Decimal
    review_count: int
    gst_rate_pct: Decimal
    specifications: dict[str, str]
    pros: list[str]
    cons: list[str]


class CompareProductsOutput(BaseModel):
    compared_count: int
    items: list[ComparedProductItem]
    best_value_product: str | None = None
    highest_rated_product: str | None = None
    summary: str


class GetUserPreferencesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID


class UserPreferencesToolOutput(BaseModel):
    user_id: uuid.UUID
    full_name: str
    preferred_language: str
    preferred_currency: str
    clothing_sizes: dict[str, str]
    shoe_size: str | None
    preferred_brands: list[str]
    excluded_brands: list[str]
    preferred_categories: list[str]
    product_preferences: dict[str, Any]
    budget_min_inr: Decimal | None
    budget_max_inr: Decimal | None


class SaveUserPreferencesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    preferred_language: str | None = None
    clothing_sizes: dict[str, str] | None = None
    shoe_size: str | None = None
    preferred_brands: list[str] | None = None
    excluded_brands: list[str] | None = None
    preferred_categories: list[str] | None = None
    product_preferences: dict[str, Any] | None = None
    budget_min_inr: Decimal | None = Field(default=None, ge=Decimal("0"))
    budget_max_inr: Decimal | None = Field(default=None, ge=Decimal("0"))


class GetCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID


class AddToCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    merchant_id: uuid.UUID
    product_variant_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=50)


class RemoveFromCartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: uuid.UUID


class UpdateCartQuantityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: uuid.UUID
    quantity: int = Field(..., ge=1, le=50)


class GetOrderStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    order_number: str | None = None


class OrderStatusSummary(BaseModel):
    order_id: uuid.UUID
    order_number: str
    status: str
    currency: str
    total_amount: Decimal
    item_count: int
    items: list[dict[str, Any]]
    shipments: list[dict[str, Any]]
    can_cancel: bool
    return_eligible: bool


class GetOrderStatusOutput(BaseModel):
    orders: list[OrderStatusSummary]


class CreateReturnRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID
    reason_code: str = Field(default="CUSTOMER_REQUEST", max_length=64)
    reason_details: str = Field(..., min_length=3, max_length=1000)
    action_type: Literal["RETURN", "CANCEL"] = "RETURN"


class CreateReturnRequestOutput(BaseModel):
    eligible: bool
    action_type: str
    order_id: uuid.UUID
    order_number: str
    return_id: uuid.UUID | None = None
    return_number: str | None = None
    refund_request_id: uuid.UUID | None = None
    refund_status: str | None = None
    authorization_required: bool = True
    message: str


class CreateSupportTicketInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    merchant_id: uuid.UUID | None = None
    category: str = Field(default="ORDER_SUPPORT", max_length=64)
    subject: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5, max_length=2000)
    priority: Literal["LOW", "MEDIUM", "HIGH", "URGENT"] = "MEDIUM"


class CreateSupportTicketOutput(BaseModel):
    ticket_id: uuid.UUID
    ticket_number: str
    status: str
    priority: str
    category: str
    subject: str


class ValidateCheckoutToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    cart_id: uuid.UUID | None = None
    coupon_code: str | None = Field(default=None, max_length=50)
    shipping_address_id: uuid.UUID | None = None


class CreateCheckoutSessionToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    cart_id: uuid.UUID | None = None
    coupon_code: str | None = Field(default=None, max_length=50)
    shipping_address_id: uuid.UUID | None = None
    idempotency_key: str = Field(..., min_length=6, max_length=128)


class GetCheckoutSessionToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkout_id: uuid.UUID


class ConfirmCheckoutToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkout_id: uuid.UUID
    user_id: uuid.UUID
    explicit_user_confirmation: bool = False
    confirmation_actor: Literal["AGENT", "LLM", "USER"] = "AGENT"
    idempotency_key: str = Field(default="agent_blocked", min_length=4, max_length=128)


class ConfirmCheckoutGuardrailOutput(BaseModel):
    checkout_id: uuid.UUID
    blocked_by_guardrail: bool = True
    confirmation_required: bool = True
    allowed: bool = False
    status: str
    message: str


class GetPaymentStatusToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_reference: str = Field(..., min_length=4, max_length=128)


# ---------------------------------------------------------------------------
# Search Helpers
# ---------------------------------------------------------------------------

STOP_WORDS = {
    "i",
    "me",
    "my",
    "need",
    "want",
    "find",
    "show",
    "search",
    "looking",
    "for",
    "a",
    "an",
    "the",
    "please",
    "under",
    "below",
    "less",
    "than",
    "above",
    "over",
    "between",
    "inr",
    "rs",
    "rupees",
    "size",
    "in",
    "of",
    "with",
    "best",
    "good",
    "top",
    "buy",
    "get",
    "some",
}

CATEGORY_SYNONYMS: dict[str, str] = {
    "shoe": "footwear",
    "shoes": "footwear",
    "sneaker": "footwear",
    "sneakers": "footwear",
    "boots": "footwear",
    "footwear": "footwear",
    "running": "footwear",
    "walking": "footwear",
    "kurta": "apparel",
    "shirt": "apparel",
    "jeans": "apparel",
    "tshirt": "apparel",
    "t-shirt": "apparel",
    "clothes": "apparel",
    "apparel": "apparel",
    "fashion": "apparel",
    "headphone": "electronics",
    "headphones": "electronics",
    "earbud": "electronics",
    "earbuds": "electronics",
    "smartwatch": "electronics",
    "watch": "electronics",
    "charger": "electronics",
    "mouse": "electronics",
    "neckband": "electronics",
    "electronics": "electronics",
    "cooker": "home-kitchen",
    "flask": "home-kitchen",
    "fryer": "home-kitchen",
    "tawa": "home-kitchen",
    "fan": "home-kitchen",
    "kitchen": "home-kitchen",
    "lunch": "home-kitchen",
    "serum": "personal-care",
    "sunscreen": "personal-care",
    "cleanser": "personal-care",
    "trimmer": "personal-care",
    "cream": "personal-care",
    "skincare": "personal-care",
    "toner": "personal-care",
}


def _normalize_size_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]", "", raw.lower().replace("uk", "").replace("size", ""))


def _size_matches(variant_size: str | None, requested_size: str | None) -> bool:
    if not requested_size:
        return True
    if not variant_size:
        return False
    v_low = variant_size.lower().strip()
    r_low = requested_size.lower().strip()
    if r_low == v_low or r_low in v_low or v_low in r_low:
        return True
    return _normalize_size_token(v_low) == _normalize_size_token(r_low)


def _serialize_cart_output(cart: Any) -> CartResponse:
    resp = CartResponse.model_validate(cart)
    resp.merchant_count = len({item.merchant_id for item in cart.items})
    return resp


# ---------------------------------------------------------------------------
# Independent Async Tool Implementations
# ---------------------------------------------------------------------------


async def search_catalog(
    session: AsyncSession,
    payload: SearchCatalogInput,
    *,
    search_engine: HybridSearchEngine | None = None,
) -> SearchCatalogOutput:
    """Delegate catalog search to HybridSearchEngine (PostgreSQL FTS + pgvector + RRF)."""
    engine = _resolve_search_engine(search_engine)
    result = await engine.search(
        session,
        query=payload.query,
        category=payload.category,
        brand=payload.brand,
        size=payload.size,
        min_price=payload.min_price,
        max_price=payload.max_price,
        in_stock=True,
        preferred_brands=payload.preferred_brands,
        sort_by="relevance",
        limit=payload.limit,
        offset=0,
    )

    top_products = [
        ProductOfferSummary(
            product_id=item.product_id,
            variant_id=item.variant_id,
            merchant_id=item.merchant_id,
            merchant_name=item.merchant_name,
            merchant_integration_type=item.merchant_integration_type,
            slug=item.slug,
            name=item.name,
            brand=item.brand,
            category=item.category,
            sku=item.sku,
            variant_name=item.variant_name,
            size=item.size,
            color=item.color,
            currency=item.currency,
            mrp=item.mrp,
            selling_price=item.selling_price,
            discount_pct=item.discount_pct,
            gst_rate_pct=item.gst_rate_pct,
            available_quantity=item.available_quantity,
            average_rating=item.average_rating,
            review_count=item.review_count,
            image_url=item.image_url,
            attributes=item.attributes,
            normalized_attributes=item.normalized_attributes,
            relevance_score=item.relevance_signals.final_score,
            relevance_signals=item.relevance_signals.model_dump(mode="json"),
        )
        for item in result.items
    ]

    return SearchCatalogOutput(
        query=payload.query,
        applied_filters=result.search_metadata.applied_filters,
        total_matches=result.total,
        products=top_products,
        search_metadata=result.search_metadata.model_dump(mode="json"),
    )


async def compare_products(
    session: AsyncSession, payload: CompareProductsInput
) -> CompareProductsOutput:
    stmt = (
        select(Product)
        .where(Product.deleted_at.is_(None), Product.is_active.is_(True))
        .options(
            selectinload(Product.category),
            selectinload(Product.attributes),
            selectinload(Product.variants).selectinload(ProductVariant.prices),
        )
    )
    all_products = list((await session.execute(stmt)).scalars().unique().all())
    merchants_rows = (
        (await session.execute(select(Merchant).where(Merchant.deleted_at.is_(None))))
        .scalars()
        .all()
    )
    merchant_map = {m.id: m.name for m in merchants_rows}

    selected: list[Product] = []
    if payload.product_ids:
        id_set = set(payload.product_ids)
        selected = [p for p in all_products if p.id in id_set]
    elif payload.product_names:
        for name_hint in payload.product_names:
            hint_tokens = [
                t for t in re.findall(r"[a-z0-9]+", name_hint.lower()) if t not in STOP_WORDS
            ]
            best_match: tuple[int, Product] | None = None
            for prod in all_products:
                if prod in selected:
                    continue
                blob = f"{prod.brand} {prod.name} {prod.slug}".lower()
                hits = sum(1 for t in hint_tokens if t in blob)
                if hits > 0 and (best_match is None or hits > best_match[0]):
                    best_match = (hits, prod)
            if best_match is not None:
                selected.append(best_match[1])

    selected = selected[: payload.max_items]
    if len(selected) < 2:
        raise AppError(
            "At least 2 matching products are required for comparison.",
            error_code="INSUFFICIENT_COMPARISON_PRODUCTS",
        )

    raw_items: list[dict[str, Any]] = []
    for prod in selected:
        prices_list = [
            (p.selling_price, p.mrp, p.merchant_id)
            for v in prod.variants
            for p in v.prices
            if p.is_active
        ]
        if not prices_list:
            continue
        prices_list.sort(key=lambda row: row[0])
        best_price, mrp, best_mid = prices_list[0]
        high_price = prices_list[-1][0]
        raw_specs = {a.attribute_key: a.attribute_value for a in prod.attributes}
        specs = normalize_product_comparison_fields(
            attributes=raw_specs,
            description=prod.description,
            gst_rate_pct=prod.gst_rate_pct,
            hsn_code=prod.hsn_code,
        )
        raw_items.append(
            {
                "product": prod,
                "best_price": best_price,
                "high_price": high_price,
                "mrp": mrp,
                "best_merchant": merchant_map.get(best_mid, "Verified Merchant"),
                "specs": specs,
            }
        )

    if len(raw_items) < 2:
        raise AppError(
            "Selected products do not have active merchant prices to compare.",
            error_code="INSUFFICIENT_COMPARISON_PRICES",
        )

    min_price = min(r["best_price"] for r in raw_items)
    max_price = max(r["best_price"] for r in raw_items)
    max_rating = max(r["product"].average_rating for r in raw_items)

    compared: list[ComparedProductItem] = []
    for r in raw_items:
        prod = r["product"]
        pros: list[str] = []
        cons: list[str] = []

        if r["best_price"] == min_price:
            pros.append(f"Lowest INR price at ₹{r['best_price']} via {r['best_merchant']}")
        elif r["best_price"] == max_price and max_price > min_price:
            diff = r["best_price"] - min_price
            cons.append(f"Costs ₹{diff} more than the most affordable option")

        discount = r["mrp"] - r["best_price"]
        if discount > Decimal("0.00"):
            pros.append(f"Saves ₹{discount} off MRP (₹{r['mrp']})")

        if prod.average_rating == max_rating:
            pros.append(
                f"Top shopper rating ({prod.average_rating}/5 across {prod.review_count} reviews)"
            )
        else:
            cons.append(f"Slightly lower average rating ({prod.average_rating}/5)")

        for key, val in list(r["specs"].items())[:2]:
            pros.append(f"{key}: {val}")

        if prod.gst_rate_pct >= Decimal("18.00"):
            cons.append(f"Falls under {prod.gst_rate_pct}% GST slab (included in price)")

        if not cons:
            cons.append("Limited color/size variants compared to wider catalog")

        compared.append(
            ComparedProductItem(
                product_id=prod.id,
                name=prod.name,
                brand=prod.brand,
                category=prod.category.name if prod.category else "General",
                best_price_inr=r["best_price"],
                highest_price_inr=r["high_price"],
                mrp_inr=r["mrp"],
                best_merchant_name=r["best_merchant"],
                average_rating=prod.average_rating,
                review_count=prod.review_count,
                gst_rate_pct=prod.gst_rate_pct,
                specifications=r["specs"],
                pros=pros,
                cons=cons,
            )
        )

    best_value = min(compared, key=lambda c: c.best_price_inr).name
    highest_rated = max(compared, key=lambda c: (c.average_rating, -c.best_price_inr)).name
    summary = (
        f"Compared {len(compared)} products: '{best_value}' offers the best INR value, "
        f"while '{highest_rated}' leads on shopper ratings."
    )

    return CompareProductsOutput(
        compared_count=len(compared),
        items=compared,
        best_value_product=best_value,
        highest_rated_product=highest_rated,
        summary=summary,
    )


async def get_user_preferences(
    session: AsyncSession, payload: GetUserPreferencesInput
) -> UserPreferencesToolOutput:
    repo = UserRepository(session)
    user = await repo.get_user_by_id(payload.user_id)
    pref = user.preferences
    return UserPreferencesToolOutput(
        user_id=user.id,
        full_name=user.full_name,
        preferred_language=pref.preferred_language if pref else user.preferred_language,
        preferred_currency=pref.preferred_currency if pref else "INR",
        clothing_sizes=dict(pref.clothing_sizes) if pref else {},
        shoe_size=pref.shoe_size if pref else None,
        preferred_brands=list(pref.preferred_brands) if pref else [],
        excluded_brands=list(pref.excluded_brands) if pref else [],
        preferred_categories=list(pref.preferred_categories) if pref else [],
        product_preferences=dict(pref.product_preferences) if pref else {},
        budget_min_inr=pref.budget_min_inr if pref else None,
        budget_max_inr=pref.budget_max_inr if pref else None,
    )


async def save_user_preferences(
    session: AsyncSession, payload: SaveUserPreferencesInput
) -> UserPreferencesToolOutput:
    repo = UserRepository(session)
    existing_user = await repo.get_user_by_id(payload.user_id)
    existing_pref = existing_user.preferences

    merged_clothing = dict(existing_pref.clothing_sizes) if existing_pref else {}
    if payload.clothing_sizes:
        merged_clothing.update(payload.clothing_sizes)

    merged_brands = list(existing_pref.preferred_brands) if existing_pref else []
    if payload.preferred_brands:
        for b in payload.preferred_brands:
            if b not in merged_brands:
                merged_brands.append(b)

    merged_cats = list(existing_pref.preferred_categories) if existing_pref else []
    if payload.preferred_categories:
        for c in payload.preferred_categories:
            if c not in merged_cats:
                merged_cats.append(c)

    merged_prod_prefs = dict(existing_pref.product_preferences) if existing_pref else {}
    if payload.product_preferences:
        merged_prod_prefs.update(payload.product_preferences)

    update_req = UserPreferenceUpdateRequest(
        preferred_language=payload.preferred_language,
        clothing_sizes=merged_clothing if payload.clothing_sizes is not None else None,
        shoe_size=payload.shoe_size,
        preferred_brands=merged_brands if payload.preferred_brands is not None else None,
        excluded_brands=payload.excluded_brands,
        preferred_categories=merged_cats if payload.preferred_categories is not None else None,
        product_preferences=merged_prod_prefs if payload.product_preferences is not None else None,
        budget_min_inr=payload.budget_min_inr,
        budget_max_inr=payload.budget_max_inr,
    )
    await repo.update_preferences(payload.user_id, update_req)
    return await get_user_preferences(session, GetUserPreferencesInput(user_id=payload.user_id))


async def get_cart(session: AsyncSession, payload: GetCartInput) -> CartResponse:
    repo = CartRepository(session)
    cart = await repo.get_or_create_active_cart(CartCreateRequest(user_id=payload.user_id))
    return _serialize_cart_output(cart)


async def add_to_cart(session: AsyncSession, payload: AddToCartInput) -> CartResponse:
    repo = CartRepository(session)
    cart = await repo.add_item(
        CartItemAddRequest(
            user_id=payload.user_id,
            merchant_id=payload.merchant_id,
            product_variant_id=payload.product_variant_id,
            quantity=payload.quantity,
        )
    )
    return _serialize_cart_output(cart)


async def remove_from_cart(session: AsyncSession, payload: RemoveFromCartInput) -> CartResponse:
    repo = CartRepository(session)
    cart = await repo.remove_item(payload.item_id)
    return _serialize_cart_output(cart)


async def update_cart_quantity(
    session: AsyncSession, payload: UpdateCartQuantityInput
) -> CartResponse:
    repo = CartRepository(session)
    cart = await repo.update_item_quantity(payload.item_id, payload.quantity)
    return _serialize_cart_output(cart)


async def get_order_status(
    session: AsyncSession, payload: GetOrderStatusInput
) -> GetOrderStatusOutput:
    repo = OrderRepository(session)
    orders: list[Order] = []
    if payload.order_id is not None:
        order = await repo.get_order_by_id(payload.order_id)
        if order.user_id != payload.user_id:
            raise NotFoundError(f"Order '{payload.order_id}' was not found for this user.")
        orders = [order]
    else:
        orders = await repo.list_orders_for_user(payload.user_id, limit=10)
        if payload.order_number:
            target = payload.order_number.upper()
            orders = [o for o in orders if o.order_number.upper() == target]

    summaries: list[OrderStatusSummary] = []
    for o in orders:
        can_cancel = o.status in {"CREATED", "PAYMENT_PENDING", "CONFIRMED", "PROCESSING"}
        return_eligible = o.status == "DELIVERED"
        summaries.append(
            OrderStatusSummary(
                order_id=o.id,
                order_number=o.order_number,
                status=o.status,
                currency=o.currency,
                total_amount=o.total_amount,
                item_count=len(o.items),
                items=[
                    {
                        "order_item_id": str(i.id),
                        "product_name": i.product_name_snapshot,
                        "sku": i.sku_snapshot,
                        "quantity": i.quantity,
                        "line_total": str(i.line_total),
                        "item_status": i.item_status,
                    }
                    for i in o.items
                ],
                shipments=[
                    {
                        "carrier_name": s.carrier_name,
                        "tracking_number": s.tracking_number,
                        "status": s.status,
                    }
                    for s in o.shipments
                ],
                can_cancel=can_cancel,
                return_eligible=return_eligible,
            )
        )
    return GetOrderStatusOutput(orders=summaries)


async def create_return_request(
    session: AsyncSession, payload: CreateReturnRequestInput
) -> CreateReturnRequestOutput:
    """Validate return/cancel eligibility and prepare a PENDING refund request (no payout)."""
    repo = OrderRepository(session)
    order = await repo.get_order_by_id(payload.order_id)
    if order.user_id != payload.user_id:
        raise NotFoundError(f"Order '{payload.order_id}' was not found for this user.")

    if payload.action_type == "CANCEL":
        cancellable = {"CREATED", "PAYMENT_PENDING", "CONFIRMED", "PROCESSING"}
        if order.status not in cancellable:
            return CreateReturnRequestOutput(
                eligible=False,
                action_type="CANCEL",
                order_id=order.id,
                order_number=order.order_number,
                authorization_required=True,
                message=(
                    f"Order {order.order_number} is currently '{order.status}' and cannot be "
                    "cancelled directly. You can request a return once delivered."
                ),
            )
        refund_req = RefundRequest(
            order_id=order.id,
            user_id=payload.user_id,
            amount=order.total_amount,
            currency=order.currency,
            reason=f"Cancellation request: {payload.reason_details}",
            status="PENDING",
        )
        session.add(refund_req)
        await session.commit()
        await session.refresh(refund_req)
        return CreateReturnRequestOutput(
            eligible=True,
            action_type="CANCEL",
            order_id=order.id,
            order_number=order.order_number,
            refund_request_id=refund_req.id,
            refund_status=refund_req.status,
            authorization_required=True,
            message=(
                f"Cancellation & pending refund request prepared for order {order.order_number} "
                f"(INR {order.total_amount}). Explicit authorization is required before any "
                "financial refund is executed."
            ),
        )

    # Return eligibility check (DELIVERED within 7-day window; non-delivered cannot be returned yet)
    if order.status != "DELIVERED":
        return CreateReturnRequestOutput(
            eligible=False,
            action_type="RETURN",
            order_id=order.id,
            order_number=order.order_number,
            authorization_required=True,
            message=(
                f"Order {order.order_number} is in status '{order.status}'. Returns can only be "
                "initiated for DELIVERED orders (or submit a cancellation request before shipment)."
            ),
        )

    if order.delivered_at and utc_now() > order.delivered_at + timedelta(days=7):
        return CreateReturnRequestOutput(
            eligible=False,
            action_type="RETURN",
            order_id=order.id,
            order_number=order.order_number,
            authorization_required=True,
            message=(
                f"The 7-day return window for order {order.order_number} has expired. "
                "A support ticket can be opened for warranty assistance."
            ),
        )

    first_item = order.items[0] if order.items else None
    if first_item is None:
        raise AppError("Order has no items eligible for return.", error_code="EMPTY_ORDER")

    return_number = f"RET-{uuid.uuid4().hex[:8].upper()}"
    return_record = Return(
        return_number=return_number,
        order_id=order.id,
        order_item_id=first_item.id,
        user_id=payload.user_id,
        merchant_id=first_item.merchant_id,
        reason_code=payload.reason_code,
        reason_details=payload.reason_details,
        status="REQUESTED",
    )
    session.add(return_record)
    await session.flush()

    refund_req = RefundRequest(
        order_id=order.id,
        return_id=return_record.id,
        user_id=payload.user_id,
        amount=order.total_amount,
        currency=order.currency,
        reason=f"Return {return_number}: {payload.reason_details}",
        status="PENDING",
    )
    session.add(refund_req)
    await session.commit()
    await session.refresh(return_record)
    await session.refresh(refund_req)

    return CreateReturnRequestOutput(
        eligible=True,
        action_type="RETURN",
        order_id=order.id,
        order_number=order.order_number,
        return_id=return_record.id,
        return_number=return_record.return_number,
        refund_request_id=refund_req.id,
        refund_status=refund_req.status,
        authorization_required=True,
        message=(
            f"Return {return_record.return_number} and pending refund request prepared for "
            f"order {order.order_number}. Refund payout requires explicit payment authorization."
        ),
    )


async def create_support_ticket(
    session: AsyncSession, payload: CreateSupportTicketInput
) -> CreateSupportTicketOutput:
    user_repo = UserRepository(session)
    await user_repo.get_user_by_id(payload.user_id)

    ticket_number = f"TKT-{uuid.uuid4().hex[:8].upper()}"
    ticket = SupportTicket(
        ticket_number=ticket_number,
        user_id=payload.user_id,
        order_id=payload.order_id,
        merchant_id=payload.merchant_id,
        category=payload.category,
        subject=payload.subject,
        description=payload.description,
        priority=payload.priority,
        status="OPEN",
    )
    session.add(ticket)
    await session.commit()
    await session.refresh(ticket)
    return CreateSupportTicketOutput(
        ticket_id=ticket.id,
        ticket_number=ticket.ticket_number,
        status=ticket.status,
        priority=ticket.priority,
        category=ticket.category,
        subject=ticket.subject,
    )


async def validate_checkout_tool(
    session: AsyncSession,
    payload: ValidateCheckoutToolInput,
    *,
    checkout_service: CheckoutExecutionService | None = None,
) -> CheckoutValidationResponse:
    svc = _resolve_checkout_service(checkout_service)
    return await svc.validate_checkout(
        session,
        CheckoutValidateRequest(
            user_id=payload.user_id,
            cart_id=payload.cart_id,
            coupon_code=payload.coupon_code,
            shipping_address_id=payload.shipping_address_id,
        ),
    )


async def create_checkout_session_tool(
    session: AsyncSession,
    payload: CreateCheckoutSessionToolInput,
    *,
    checkout_service: CheckoutExecutionService | None = None,
) -> CheckoutSessionResponse:
    svc = _resolve_checkout_service(checkout_service)
    return await svc.create_checkout_session(
        session,
        CheckoutCreateRequest(
            user_id=payload.user_id,
            cart_id=payload.cart_id,
            coupon_code=payload.coupon_code,
            shipping_address_id=payload.shipping_address_id,
            idempotency_key=payload.idempotency_key,
        ),
    )


async def get_checkout_session_tool(
    session: AsyncSession,
    payload: GetCheckoutSessionToolInput,
    *,
    checkout_service: CheckoutExecutionService | None = None,
) -> CheckoutSessionResponse:
    svc = _resolve_checkout_service(checkout_service)
    return await svc.get_checkout_session(session, payload.checkout_id)


async def confirm_checkout_tool(
    session: AsyncSession,
    payload: ConfirmCheckoutToolInput,
    *,
    checkout_service: CheckoutExecutionService | None = None,
) -> ConfirmCheckoutGuardrailOutput:
    """HARD GUARDRAIL: Agents/LLMs can NEVER confirm checkout or initiate payment."""
    svc = _resolve_checkout_service(checkout_service)
    chk = await svc.get_checkout_session(session, payload.checkout_id)
    return ConfirmCheckoutGuardrailOutput(
        checkout_id=chk.checkout_id,
        blocked_by_guardrail=True,
        confirmation_required=True,
        allowed=False,
        status=chk.status,
        message=(
            "Blocked by deterministic checkout guardrail: AI agents and LLMs cannot confirm "
            "orders or initiate payments. Please explicitly confirm checkout "
            f"{chk.checkout_number} (INR {chk.total_amount}) directly in the Checkout UI."
        ),
    )


async def get_payment_status_tool(
    session: AsyncSession,
    payload: GetPaymentStatusToolInput,
    *,
    checkout_service: CheckoutExecutionService | None = None,
) -> SandboxPaymentSummary:
    svc = _resolve_checkout_service(checkout_service)
    return await svc.get_payment_status(session, payload.payment_reference)


# ---------------------------------------------------------------------------
# Step 6: Post-Purchase & Customer Resolution MCP Tools (12 Tools Total)
# ---------------------------------------------------------------------------


class GetOrderDetailsToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID


class TrackOrderToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID


class CheckCancellationEligibilityToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID


class RequestOrderCancellationToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=500)
    order_item_ids: list[uuid.UUID] | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    explicit_user_confirmation: bool = False


class RequestOrderCancellationToolOutput(BaseModel):
    order_id: uuid.UUID
    order_number: str
    executed: bool
    confirmation_required: bool
    order_status: str
    refundable_amount: Decimal
    payment_refunded: bool = False
    cancellation_reference: str | None = None
    message: str


class CheckReturnEligibilityToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID


class GetReturnStatusToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    return_id: uuid.UUID | None = None


class GetReturnStatusToolOutput(BaseModel):
    returns: list[ReturnRead]


class RequestExchangeToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID
    order_item_id: uuid.UUID | None = None
    quantity: int = Field(default=1, ge=1)
    replacement_variant_id: uuid.UUID
    reason_code: ReturnReasonCode = "SIZE_ISSUE"
    reason_details: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)
    explicit_user_confirmation: bool = False


class RequestExchangeToolOutput(BaseModel):
    order_id: uuid.UUID
    executed: bool
    confirmation_required: bool
    return_request: ReturnRead | None = None
    replacement_order_created: bool = False
    message: str


class GetRefundStatusToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    refund_id: uuid.UUID | None = None


class GetRefundStatusToolOutput(BaseModel):
    refunds: list[RefundRead]


class CreateGrievanceToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID
    shipment_id: uuid.UUID | None = None
    category: GrievanceCategory = "OTHER"
    description: str = Field(min_length=5, max_length=2000)
    evidence_urls: list[str] = Field(default_factory=list, max_length=10)
    idempotency_key: str | None = Field(default=None, max_length=128)


class GetGrievanceStatusToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    issue_id: uuid.UUID | None = None


class EscalateToHumanSupportToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    order_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=1000)
    category: str = Field(default="HUMAN_ESCALATION", max_length=64)


class EscalateToHumanSupportToolOutput(BaseModel):
    ticket_id: str
    ticket_number: str
    priority: str
    status: str
    assigned_to: str | None = None
    reason: str


async def get_order_details_tool(
    session: AsyncSession,
    payload: GetOrderDetailsToolInput,
) -> OrderResponse:
    repo = OrderRepository(session)
    order = await repo.get_order_by_id(payload.order_id)
    if order.user_id != payload.user_id:
        raise AppError(
            "You are not authorized to access this order.",
            error_code="ORDER_OWNERSHIP_DENIED",
            status_code=403,
        )
    return OrderResponse.model_validate(order)


async def track_order_tool(
    session: AsyncSession,
    payload: TrackOrderToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> OrderTrackingResponse:
    svc = _resolve_post_purchase_service(post_purchase_service)
    return await svc.get_order_tracking(session, payload.order_id, user_id=payload.user_id)


async def check_cancellation_eligibility_tool(
    session: AsyncSession,
    payload: CheckCancellationEligibilityToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> CancellationEligibilityResponse:
    svc = _resolve_post_purchase_service(post_purchase_service)
    return await svc.check_cancellation_eligibility(
        session, payload.order_id, user_id=payload.user_id
    )


async def request_order_cancellation_tool(
    session: AsyncSession,
    payload: RequestOrderCancellationToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> RequestOrderCancellationToolOutput:
    """GUARDRAIL: Requires explicit_user_confirmation=True before mutating order state."""
    svc = _resolve_post_purchase_service(post_purchase_service)
    elig = await svc.check_cancellation_eligibility(
        session, payload.order_id, user_id=payload.user_id
    )
    if not elig.eligible:
        return RequestOrderCancellationToolOutput(
            order_id=elig.order_id,
            order_number=elig.order_number,
            executed=False,
            confirmation_required=False,
            order_status=elig.order_status,
            refundable_amount=Decimal("0.00"),
            payment_refunded=False,
            message=f"Order {elig.order_number} is not eligible for cancellation: {elig.reason}",
        )
    if not payload.explicit_user_confirmation:
        return RequestOrderCancellationToolOutput(
            order_id=elig.order_id,
            order_number=elig.order_number,
            executed=False,
            confirmation_required=True,
            order_status=elig.order_status,
            refundable_amount=elig.cancellable_amount,
            payment_refunded=False,
            message=(
                f"Explicit user authorization and confirmation is required before cancelling "
                f"order {elig.order_number} (refundable: ₹{elig.cancellable_amount}). "
                "Please confirm in the Orders UI; no order state or refund was mutated."
            ),
        )
    res = await svc.cancel_order(
        session,
        payload.order_id,
        CancelOrderRequest(
            user_id=payload.user_id,
            reason=payload.reason,
            order_item_ids=payload.order_item_ids,
            idempotency_key=payload.idempotency_key,
            actor_type="AGENT",
        ),
    )
    return RequestOrderCancellationToolOutput(
        order_id=res.order_id,
        order_number=res.order_number,
        executed=True,
        confirmation_required=False,
        order_status=res.order_status,
        refundable_amount=res.refundable_amount,
        payment_refunded=False,
        cancellation_reference=res.cancellation_reference,
        message=res.refund_note,
    )


async def check_return_eligibility_tool(
    session: AsyncSession,
    payload: CheckReturnEligibilityToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> ReturnEligibilityResponse:
    svc = _resolve_post_purchase_service(post_purchase_service)
    return await svc.check_return_eligibility(session, payload.order_id, user_id=payload.user_id)


async def get_return_status_tool(
    session: AsyncSession,
    payload: GetReturnStatusToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> GetReturnStatusToolOutput:
    svc = _resolve_post_purchase_service(post_purchase_service)
    if payload.return_id is not None:
        ret = await svc.get_return(session, payload.return_id, user_id=payload.user_id)
        return GetReturnStatusToolOutput(returns=[ret])
    if payload.order_id is not None:
        listed = await svc.list_order_returns(session, payload.order_id, user_id=payload.user_id)
        return GetReturnStatusToolOutput(returns=listed.returns)
    raise AppError(
        "Either order_id or return_id must be provided.",
        error_code="MISSING_RETURN_FILTER",
        status_code=422,
    )


async def request_exchange_tool(
    session: AsyncSession,
    payload: RequestExchangeToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> RequestExchangeToolOutput:
    """GUARDRAIL: Requires explicit_user_confirmation=True before creating exchange request."""
    svc = _resolve_post_purchase_service(post_purchase_service)
    elig = await svc.check_return_eligibility(session, payload.order_id, user_id=payload.user_id)
    if not elig.eligible:
        return RequestExchangeToolOutput(
            order_id=payload.order_id,
            executed=False,
            confirmation_required=False,
            replacement_order_created=False,
            message=f"Order {elig.order_number} is not eligible for exchange: {elig.reason}",
        )
    if not payload.explicit_user_confirmation:
        return RequestExchangeToolOutput(
            order_id=payload.order_id,
            executed=False,
            confirmation_required=True,
            replacement_order_created=False,
            message=(
                "Explicit user authorization and confirmation is required before creating an "
                f"exchange request for order {elig.order_number}. "
                "No replacement order has been created."
            ),
        )
    ret = await svc.create_return_request(
        session,
        payload.order_id,
        CreateReturnRequest(
            user_id=payload.user_id,
            order_item_id=payload.order_item_id,
            quantity=payload.quantity,
            return_type="EXCHANGE",
            reason_code=payload.reason_code,
            reason_details=payload.reason_details,
            replacement_variant_id=payload.replacement_variant_id,
            idempotency_key=payload.idempotency_key,
        ),
    )
    return RequestExchangeToolOutput(
        order_id=payload.order_id,
        executed=True,
        confirmation_required=False,
        return_request=ret,
        replacement_order_created=ret.replacement_order_id is not None,
        message=(
            f"Exchange request {ret.return_number} submitted. Replacement variant stock verified; "
            "replacement order has NOT been created yet pending return receipt."
        ),
    )


async def get_refund_status_tool(
    session: AsyncSession,
    payload: GetRefundStatusToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> GetRefundStatusToolOutput:
    svc = _resolve_post_purchase_service(post_purchase_service)
    if payload.refund_id is not None:
        rf = await svc.get_refund(session, payload.refund_id, user_id=payload.user_id)
        return GetRefundStatusToolOutput(refunds=[rf])
    if payload.order_id is not None:
        rfs = await svc.list_order_refunds(session, payload.order_id, user_id=payload.user_id)
        return GetRefundStatusToolOutput(refunds=rfs)
    raise AppError(
        "Either order_id or refund_id must be provided.",
        error_code="MISSING_REFUND_FILTER",
        status_code=422,
    )


async def create_grievance_tool(
    session: AsyncSession,
    payload: CreateGrievanceToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> GrievanceRead:
    svc = _resolve_post_purchase_service(post_purchase_service)
    return await svc.create_grievance(
        session,
        CreateGrievanceRequest(
            user_id=payload.user_id,
            order_id=payload.order_id,
            shipment_id=payload.shipment_id,
            category=payload.category,
            description=payload.description,
            evidence_urls=payload.evidence_urls,
            idempotency_key=payload.idempotency_key,
        ),
    )


async def get_grievance_status_tool(
    session: AsyncSession,
    payload: GetGrievanceStatusToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> GrievanceListResponse:
    svc = _resolve_post_purchase_service(post_purchase_service)
    if payload.issue_id is not None:
        issue = await svc.get_grievance(session, payload.issue_id, user_id=payload.user_id)
        return GrievanceListResponse(total=1, issues=[issue])
    return await svc.list_grievances(
        session,
        user_id=payload.user_id,
        order_id=payload.order_id,
    )


async def escalate_to_human_support_tool(
    session: AsyncSession,
    payload: EscalateToHumanSupportToolInput,
    *,
    post_purchase_service: PostPurchaseService | None = None,
) -> EscalateToHumanSupportToolOutput:
    svc = _resolve_post_purchase_service(post_purchase_service)
    res = await svc.escalate_to_human_support(
        session,
        user_id=payload.user_id,
        order_id=payload.order_id,
        reason=payload.reason,
        category=payload.category,
    )
    return EscalateToHumanSupportToolOutput(**res)


# ---------------------------------------------------------------------------
# Step 7: Autonomous Operations MCP Tools (Read/Inspect Only — No Raw Mutations)
# ---------------------------------------------------------------------------


class OpsEmptyFilterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=25, ge=1, le=100)


class OpsSreHealthSummaryOutput(BaseModel):
    runtime_metrics: dict[str, Any]
    global_kill_switch: bool


class OpsIncidentsFilterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    severity: str | None = None
    limit: int = Field(default=25, ge=1, le=100)


class OpsRiskFindingsFilterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_status: str | None = None
    severity: str | None = None
    limit: int = Field(default=25, ge=1, le=100)


async def ops_sre_health_summary_tool(
    session: AsyncSession,
    _payload: OpsEmptyFilterInput,
) -> OpsSreHealthSummaryOutput:
    fw = AutonomousOpsFramework()
    ctrl = await fw.get_or_create_control(session)
    return OpsSreHealthSummaryOutput(
        runtime_metrics=get_runtime_metrics().snapshot(),
        global_kill_switch=ctrl.global_kill_switch,
    )


async def ops_sre_list_incidents_tool(
    session: AsyncSession,
    payload: OpsIncidentsFilterInput,
) -> IncidentListResponse:
    sre = SreDevOpsAgentService(AutonomousOpsFramework())
    return await sre.list_incidents(
        session, status=payload.status, severity=payload.severity, limit=payload.limit
    )


async def ops_catalog_list_reports_tool(
    session: AsyncSession,
    payload: OpsEmptyFilterInput,
) -> CatalogReportListResponse:
    from app.modules.hybrid_catalog_search.ingestion import CatalogIngestionService

    cat = CatalogMerchantOnboardingAgentService(
        AutonomousOpsFramework(),
        CatalogIngestionService(embedding_provider=EmbeddingProvider(Settings())),
    )
    return await cat.list_reports(session, limit=payload.limit)


async def ops_growth_compute_insights_tool(
    session: AsyncSession,
    _payload: OpsEmptyFilterInput,
) -> GrowthInsightsResponse:
    growth = GrowthMarginAgentService(AutonomousOpsFramework())
    return await growth.compute_growth_insights(session)


async def ops_growth_list_campaigns_tool(
    session: AsyncSession,
    payload: OpsEmptyFilterInput,
) -> GrowthCampaignListResponse:
    growth = GrowthMarginAgentService(AutonomousOpsFramework())
    return await growth.list_campaigns(session, limit=payload.limit)


async def ops_finance_list_reconciliations_tool(
    session: AsyncSession,
    payload: OpsEmptyFilterInput,
) -> ReconciliationBatchListResponse:
    fin = FinanceFraudSentinelService(AutonomousOpsFramework())
    return await fin.list_batches(session, limit=payload.limit)


async def ops_finance_list_risk_findings_tool(
    session: AsyncSession,
    payload: OpsRiskFindingsFilterInput,
) -> FraudRiskFindingListResponse:
    fin = FinanceFraudSentinelService(AutonomousOpsFramework())
    return await fin.list_risk_findings(
        session,
        review_status=payload.review_status,
        severity=payload.severity,
        limit=payload.limit,
    )


async def ops_list_pending_approvals_tool(
    session: AsyncSession,
    payload: OpsEmptyFilterInput,
) -> OpsApprovalListResponse:
    fw = AutonomousOpsFramework()
    items = await fw.list_approvals(session, status="PENDING", limit=payload.limit)
    return OpsApprovalListResponse(total=len(items), approvals=items)


# ---------------------------------------------------------------------------
# Step 8: Multimodal Visual Discovery MCP Tools (Read-Only, Non-Purchasing)
# ---------------------------------------------------------------------------


class ExtractVisualAttributesToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_base64: str = Field(..., min_length=16)
    mime_type: str = Field(default="image/png", max_length=64)
    filename: str | None = Field(default=None, max_length=200)
    user_hint: str | None = Field(default=None, max_length=500)


class VisualProductSearchToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    image_base64: str = Field(..., min_length=16)
    mime_type: str = Field(default="image/png", max_length=64)
    filename: str | None = Field(default=None, max_length=200)
    user_hint: str | None = Field(default=None, max_length=500)
    max_price: float | None = Field(default=None, ge=0)
    limit: int = Field(default=5, ge=1, le=10)


async def extract_visual_attributes_tool(
    _session: AsyncSession,
    payload: ExtractVisualAttributesToolInput,
) -> VisualAttributes:
    raw = decode_base64_payload(payload.image_base64)
    validated = validate_and_sanitize_image(raw, content_type=payload.mime_type)
    res = await LocalDemoVisionAdapter().extract_attributes(
        validated.sanitized_bytes,
        mime_type=validated.mime_type,
        filename=payload.filename,
        user_hint=payload.user_hint,
    )
    return res.attributes


async def visual_product_search_tool(
    session: AsyncSession,
    payload: VisualProductSearchToolInput,
    *,
    search_engine: HybridSearchEngine | None = None,
) -> VisualSearchResponse:
    svc = VoiceMultimodalPipelineService(
        settings=Settings(),
        hybrid_search_engine=_resolve_search_engine(search_engine),
    )
    raw = decode_base64_payload(payload.image_base64)
    return await svc.execute_visual_search(
        session,
        user_id=payload.user_id,
        session_id=None,
        image_bytes=raw,
        mime_type=payload.mime_type,
        filename=payload.filename,
        user_hint=payload.user_hint,
        max_price=payload.max_price,
        limit=payload.limit,
    )


# ---------------------------------------------------------------------------
# Step 9: Universal Cart & Coupon Optimization Read-Only MCP Tools (2 Tools)
# ---------------------------------------------------------------------------


class PreviewUniversalCartToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    auto_optimize_coupons: bool = True


class OptimizeCartCouponsToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    coupon_codes: list[str] = Field(default_factory=list, max_length=16)
    auto_optimize: bool = True


async def preview_universal_cart_tool(
    session: AsyncSession,
    payload: PreviewUniversalCartToolInput,
) -> CheckoutValidationResponse:
    validator = CheckoutValidationEngine()
    return await validator.validate(
        session,
        user_id=payload.user_id,
        auto_optimize_coupons=payload.auto_optimize_coupons,
        lock_for_checkout=False,
    )


async def optimize_cart_coupons_tool(
    session: AsyncSession,
    payload: OptimizeCartCouponsToolInput,
) -> CouponOptimizationResult:
    validator = CheckoutValidationEngine()
    val = await validator.validate(
        session,
        user_id=payload.user_id,
        coupon_codes=payload.coupon_codes or None,
        auto_optimize_coupons=payload.auto_optimize,
        lock_for_checkout=False,
    )
    if val.coupon_optimization is not None:
        return val.coupon_optimization
    return CouponOptimizationResult(
        subtotal_inr=val.totals.subtotal_inr,
        delivery_charge_inr=val.totals.delivery_charge_inr,
        original_payable_inr=val.totals.payable_total_inr,
        optimized_payable_inr=val.totals.payable_total_inr,
    )


# ---------------------------------------------------------------------------
# Step 10: Autonomous Price-Drop & Restock Watchdog MCP Tools (4 Tools)
# ---------------------------------------------------------------------------


class ListWatchRulesToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    status: str | None = None


class ListWatchRulesToolOutput(BaseModel):
    rules: list[WatchRuleRead] = Field(default_factory=list)


class GetPriceHistoryToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: uuid.UUID
    product_variant_id: uuid.UUID | None = None
    limit: int = Field(default=30, ge=1, le=200)


class SummarizeWatchdogToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID


async def list_watch_rules_tool(
    session: AsyncSession, payload: ListWatchRulesToolInput
) -> ListWatchRulesToolOutput:
    svc = PriceRestockWatchdogService()
    rules = await svc.list_rules(session, user_id=payload.user_id, status_filter=payload.status)
    return ListWatchRulesToolOutput(rules=rules)


async def get_price_history_tool(
    session: AsyncSession, payload: GetPriceHistoryToolInput
) -> ProductPriceHistoryResponse:
    svc = PriceRestockWatchdogService()
    return await svc.get_product_price_history(
        session,
        product_id=payload.product_id,
        product_variant_id=payload.product_variant_id,
        limit=payload.limit,
    )


async def summarize_watchdog_recommendation_tool(
    session: AsyncSession, payload: SummarizeWatchdogToolInput
) -> WatchdogRecommendationResponse:
    svc = PriceRestockWatchdogService()
    return await svc.build_agent_recommendation(session, user_id=payload.user_id)


async def create_watch_rule_tool(
    session: AsyncSession, payload: WatchRuleCreateRequest
) -> WatchRuleRead:
    # Guardrail: MCP alert creation NEVER enables auto-order purchase authorization
    safe_payload = payload.model_copy(
        update={
            "auto_order_enabled": False,
            "auto_order_consent_confirmed": False,
            "auto_order_payment_auth_ref": None,
        }
    )
    svc = PriceRestockWatchdogService()
    return await svc.create_rule(session, safe_payload)


# ---------------------------------------------------------------------------
# Step 11: ONDC Beckn Buyer App Read-Only / Advisory MCP Tools (3 Tools)
# Guardrail: NO MCP tool may confirm ONDC orders or initiate payments.
# ---------------------------------------------------------------------------


class OndcSearchOffersToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    query: str = Field(..., min_length=1, max_length=200)
    city: str = Field(default="std:080", max_length=32)
    max_price_inr: Decimal | None = Field(default=None, gt=0)


class OndcExplainTransactionToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    transaction_id: str = Field(..., min_length=8, max_length=64)


class OndcNetworkHealthToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


async def ondc_search_offers_tool(
    session: AsyncSession, payload: OndcSearchOffersToolInput
) -> OndcSearchResponse:
    svc = OndcBuyerAppService(settings=Settings())
    return await svc.search(
        session,
        OndcSearchRequest(
            user_id=payload.user_id,
            query=payload.query,
            city=payload.city,
            max_price_inr=payload.max_price_inr,
        ),
    )


async def ondc_explain_transaction_tool(
    session: AsyncSession, payload: OndcExplainTransactionToolInput
) -> OndcTransactionDetailResponse:
    svc = OndcBuyerAppService(settings=Settings())
    return await svc.get_transaction_detail(
        session,
        transaction_id=payload.transaction_id,
        user_id=payload.user_id,
    )


async def ondc_network_health_tool(
    session: AsyncSession, _payload: OndcNetworkHealthToolInput
) -> OndcNetworkHealthResponse:
    svc = OndcBuyerAppService(settings=Settings())
    return await svc.get_network_health(session)


# ---------------------------------------------------------------------------
# MCP-Ready Tool Registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MCPToolSpec:
    """MCP-compatible tool metadata & Pydantic-validated async handler."""

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: Callable[[AsyncSession, Any], Awaitable[BaseModel]]
    mutating: bool = False
    requires_authorization: bool = False

    def to_mcp_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "mutating": self.mutating,
            "requires_authorization": self.requires_authorization,
            "inputSchema": self.input_model.model_json_schema(),
            "outputSchema": self.output_model.model_json_schema(),
        }


MCP_TOOL_REGISTRY: dict[str, MCPToolSpec] = {
    "search_catalog": MCPToolSpec(
        name="search_catalog",
        description=(
            "Search PostgreSQL product catalog by query, category, brand, size, and INR price."
        ),
        input_model=SearchCatalogInput,
        output_model=SearchCatalogOutput,
        handler=search_catalog,
        mutating=False,
    ),
    "compare_products": MCPToolSpec(
        name="compare_products",
        description=(
            "Compare 2-3 products on INR prices, merchant offers, ratings, specs, and pros/cons."
        ),
        input_model=CompareProductsInput,
        output_model=CompareProductsOutput,
        handler=compare_products,
        mutating=False,
    ),
    "get_user_preferences": MCPToolSpec(
        name="get_user_preferences",
        description=(
            "Retrieve persistent shopper preferences (sizes, brands, budget) from PostgreSQL."
        ),
        input_model=GetUserPreferencesInput,
        output_model=UserPreferencesToolOutput,
        handler=get_user_preferences,
        mutating=False,
    ),
    "save_user_preferences": MCPToolSpec(
        name="save_user_preferences",
        description=(
            "Persist shopper sizes, preferred brands, categories, and INR budget in PostgreSQL."
        ),
        input_model=SaveUserPreferencesInput,
        output_model=UserPreferencesToolOutput,
        handler=save_user_preferences,
        mutating=True,
    ),
    "get_cart": MCPToolSpec(
        name="get_cart",
        description="Retrieve or initialize the shopper's active multi-merchant universal cart.",
        input_model=GetCartInput,
        output_model=CartResponse,
        handler=get_cart,
        mutating=False,
    ),
    "add_to_cart": MCPToolSpec(
        name="add_to_cart",
        description=(
            "Validate inventory and add a merchant-attributed variant to the universal cart."
        ),
        input_model=AddToCartInput,
        output_model=CartResponse,
        handler=add_to_cart,
        mutating=True,
    ),
    "remove_from_cart": MCPToolSpec(
        name="remove_from_cart",
        description="Remove an item from the universal cart and recalculate GST and delivery.",
        input_model=RemoveFromCartInput,
        output_model=CartResponse,
        handler=remove_from_cart,
        mutating=True,
    ),
    "update_cart_quantity": MCPToolSpec(
        name="update_cart_quantity",
        description="Update line-item quantity with stock validation and atomic INR totals.",
        input_model=UpdateCartQuantityInput,
        output_model=CartResponse,
        handler=update_cart_quantity,
        mutating=True,
    ),
    "get_order_status": MCPToolSpec(
        name="get_order_status",
        description="Retrieve shopper orders, shipments, and cancel/return eligibility.",
        input_model=GetOrderStatusInput,
        output_model=GetOrderStatusOutput,
        handler=get_order_status,
        mutating=False,
    ),
    "create_return_request": MCPToolSpec(
        name="create_return_request",
        description=(
            "Validate eligibility and prepare a return/cancellation with a PENDING refund request."
        ),
        input_model=CreateReturnRequestInput,
        output_model=CreateReturnRequestOutput,
        handler=create_return_request,
        mutating=True,
        requires_authorization=True,
    ),
    "create_support_ticket": MCPToolSpec(
        name="create_support_ticket",
        description="Create a persistent customer support ticket linked to user and order.",
        input_model=CreateSupportTicketInput,
        output_model=CreateSupportTicketOutput,
        handler=create_support_ticket,
        mutating=True,
    ),
    "validate_checkout": MCPToolSpec(
        name="validate_checkout",
        description=(
            "Deterministically revalidate cart items against live PostgreSQL prices, "
            "stock, GST, delivery charges, and coupons."
        ),
        input_model=ValidateCheckoutToolInput,
        output_model=CheckoutValidationResponse,
        handler=validate_checkout_tool,
        mutating=False,
    ),
    "create_checkout_session": MCPToolSpec(
        name="create_checkout_session",
        description=(
            "Lock inventory reservations and create an immutable AWAITING_CONFIRMATION "
            "checkout snapshot without initiating payment."
        ),
        input_model=CreateCheckoutSessionToolInput,
        output_model=CheckoutSessionResponse,
        handler=create_checkout_session_tool,
        mutating=True,
    ),
    "get_checkout_session": MCPToolSpec(
        name="get_checkout_session",
        description="Retrieve an existing checkout session snapshot, state, and payment status.",
        input_model=GetCheckoutSessionToolInput,
        output_model=CheckoutSessionResponse,
        handler=get_checkout_session_tool,
        mutating=False,
    ),
    "confirm_checkout": MCPToolSpec(
        name="confirm_checkout",
        description=(
            "Guardrail-protected tool: blocks agent payment confirmation and instructs the "
            "shopper to explicitly confirm in the Checkout UI."
        ),
        input_model=ConfirmCheckoutToolInput,
        output_model=ConfirmCheckoutGuardrailOutput,
        handler=confirm_checkout_tool,
        mutating=False,
        requires_authorization=True,
    ),
    "get_payment_status": MCPToolSpec(
        name="get_payment_status",
        description="Check local sandbox payment status and linked order ID by payment reference.",
        input_model=GetPaymentStatusToolInput,
        output_model=SandboxPaymentSummary,
        handler=get_payment_status_tool,
        mutating=False,
    ),
    "get_order_details": MCPToolSpec(
        name="get_order_details",
        description="Retrieve full order details with ownership verification.",
        input_model=GetOrderDetailsToolInput,
        output_model=OrderResponse,
        handler=get_order_details_tool,
        mutating=False,
    ),
    "track_order": MCPToolSpec(
        name="track_order",
        description=(
            "Retrieve multi-merchant shipment tracking and append-only event timeline "
            "(clearly labelled simulated when local tracking adapter is active)."
        ),
        input_model=TrackOrderToolInput,
        output_model=OrderTrackingResponse,
        handler=track_order_tool,
        mutating=False,
    ),
    "check_cancellation_eligibility": MCPToolSpec(
        name="check_cancellation_eligibility",
        description="Deterministically check full and item-level cancellation eligibility.",
        input_model=CheckCancellationEligibilityToolInput,
        output_model=CancellationEligibilityResponse,
        handler=check_cancellation_eligibility_tool,
        mutating=False,
    ),
    "request_order_cancellation": MCPToolSpec(
        name="request_order_cancellation",
        description=(
            "Guardrail-protected cancellation tool requiring explicit user confirmation; "
            "releases stock safely and never silently marks payment refunded."
        ),
        input_model=RequestOrderCancellationToolInput,
        output_model=RequestOrderCancellationToolOutput,
        handler=request_order_cancellation_tool,
        mutating=True,
        requires_authorization=True,
    ),
    "check_return_eligibility": MCPToolSpec(
        name="check_return_eligibility",
        description="Check return/exchange windows and product-level returnability policies.",
        input_model=CheckReturnEligibilityToolInput,
        output_model=ReturnEligibilityResponse,
        handler=check_return_eligibility_tool,
        mutating=False,
    ),
    "get_return_status": MCPToolSpec(
        name="get_return_status",
        description="Retrieve return or exchange lifecycle status and reverse pickup tracking.",
        input_model=GetReturnStatusToolInput,
        output_model=GetReturnStatusToolOutput,
        handler=get_return_status_tool,
        mutating=False,
    ),
    "request_exchange": MCPToolSpec(
        name="request_exchange",
        description=(
            "Guardrail-protected exchange tool verifying replacement variant stock and "
            "requiring explicit user confirmation without fabricating replacement orders."
        ),
        input_model=RequestExchangeToolInput,
        output_model=RequestExchangeToolOutput,
        handler=request_exchange_tool,
        mutating=True,
        requires_authorization=True,
    ),
    "get_refund_status": MCPToolSpec(
        name="get_refund_status",
        description="Retrieve deterministic refund status, approval state, and sandbox reference.",
        input_model=GetRefundStatusToolInput,
        output_model=GetRefundStatusToolOutput,
        handler=get_refund_status_tool,
        mutating=False,
    ),
    "create_grievance": MCPToolSpec(
        name="create_grievance",
        description="Open an ONDC IGM-compatible grievance issue (simulated local network).",
        input_model=CreateGrievanceToolInput,
        output_model=GrievanceRead,
        handler=create_grievance_tool,
        mutating=True,
    ),
    "get_grievance_status": MCPToolSpec(
        name="get_grievance_status",
        description="Retrieve ONDC IGM grievance status, SLA deadlines, and event timeline.",
        input_model=GetGrievanceStatusToolInput,
        output_model=GrievanceListResponse,
        handler=get_grievance_status_tool,
        mutating=False,
    ),
    "escalate_to_human_support": MCPToolSpec(
        name="escalate_to_human_support",
        description="Escalate an order or dispute to the human resolution queue.",
        input_model=EscalateToHumanSupportToolInput,
        output_model=EscalateToHumanSupportToolOutput,
        handler=escalate_to_human_support_tool,
        mutating=True,
    ),
    "ops_sre_health_summary": MCPToolSpec(
        name="ops_sre_health_summary",
        description="Inspect runtime HTTP metrics, active simulated faults, and kill-switch state.",
        input_model=OpsEmptyFilterInput,
        output_model=OpsSreHealthSummaryOutput,
        handler=ops_sre_health_summary_tool,
        mutating=False,
    ),
    "ops_sre_list_incidents": MCPToolSpec(
        name="ops_sre_list_incidents",
        description="List SRE incidents with P1-P4 severity, RCA, and remediation status.",
        input_model=OpsIncidentsFilterInput,
        output_model=IncidentListResponse,
        handler=ops_sre_list_incidents_tool,
        mutating=False,
    ),
    "ops_catalog_list_reports": MCPToolSpec(
        name="ops_catalog_list_reports",
        description="List merchant catalog onboarding quality and compliance reports.",
        input_model=OpsEmptyFilterInput,
        output_model=CatalogReportListResponse,
        handler=ops_catalog_list_reports_tool,
        mutating=False,
    ),
    "ops_growth_compute_insights": MCPToolSpec(
        name="ops_growth_compute_insights",
        description="Compute live cart abandonment, conversion, cohort, and AOV insights.",
        input_model=OpsEmptyFilterInput,
        output_model=GrowthInsightsResponse,
        handler=ops_growth_compute_insights_tool,
        mutating=False,
    ),
    "ops_growth_list_campaigns": MCPToolSpec(
        name="ops_growth_list_campaigns",
        description="List margin-guarded growth campaigns and consent audit summaries.",
        input_model=OpsEmptyFilterInput,
        output_model=GrowthCampaignListResponse,
        handler=ops_growth_list_campaigns_tool,
        mutating=False,
    ),
    "ops_finance_list_reconciliations": MCPToolSpec(
        name="ops_finance_list_reconciliations",
        description="List deterministic financial reconciliation batches and discrepancy counts.",
        input_model=OpsEmptyFilterInput,
        output_model=ReconciliationBatchListResponse,
        handler=ops_finance_list_reconciliations_tool,
        mutating=False,
    ),
    "ops_finance_list_risk_findings": MCPToolSpec(
        name="ops_finance_list_risk_findings",
        description="List explainable RISK_FLAGGED finance and fraud anomalies awaiting review.",
        input_model=OpsRiskFindingsFilterInput,
        output_model=FraudRiskFindingListResponse,
        handler=ops_finance_list_risk_findings_tool,
        mutating=False,
    ),
    "ops_list_pending_approvals": MCPToolSpec(
        name="ops_list_pending_approvals",
        description="List pending human governance approvals across all autonomous ops agents.",
        input_model=OpsEmptyFilterInput,
        output_model=OpsApprovalListResponse,
        handler=ops_list_pending_approvals_tool,
        mutating=False,
    ),
    "extract_visual_attributes": MCPToolSpec(
        name="extract_visual_attributes",
        description="Strip EXIF and extract structured product visual attributes (no face/PII).",
        input_model=ExtractVisualAttributesToolInput,
        output_model=VisualAttributes,
        handler=extract_visual_attributes_tool,
        mutating=False,
    ),
    "visual_product_search": MCPToolSpec(
        name="visual_product_search",
        description="Search the existing hybrid PostgreSQL catalog using visual attributes.",
        input_model=VisualProductSearchToolInput,
        output_model=VisualSearchResponse,
        handler=visual_product_search_tool,
        mutating=False,
    ),
    "preview_universal_cart": MCPToolSpec(
        name="preview_universal_cart",
        description=(
            "Preview merchant-grouped universal cart totals, shipping thresholds, "
            "delivery estimates, GST breakup, and price-change alerts (read-only)."
        ),
        input_model=PreviewUniversalCartToolInput,
        output_model=CheckoutValidationResponse,
        handler=preview_universal_cart_tool,
        mutating=False,
    ),
    "optimize_cart_coupons": MCPToolSpec(
        name="optimize_cart_coupons",
        description=(
            "Deterministically evaluate eligible and rejected coupons and select the "
            "valid lowest-payable combination within Growth margin guardrails (read-only)."
        ),
        input_model=OptimizeCartCouponsToolInput,
        output_model=CouponOptimizationResult,
        handler=optimize_cart_coupons_tool,
        mutating=False,
    ),
    "list_watch_rules": MCPToolSpec(
        name="list_watch_rules",
        description="List a shopper's price-drop and restock watch rules (read-only).",
        input_model=ListWatchRulesToolInput,
        output_model=ListWatchRulesToolOutput,
        handler=list_watch_rules_tool,
        mutating=False,
    ),
    "get_price_history": MCPToolSpec(
        name="get_price_history",
        description="Retrieve recorded product price/stock history and advisory buy/wait signal.",
        input_model=GetPriceHistoryToolInput,
        output_model=ProductPriceHistoryResponse,
        handler=get_price_history_tool,
        mutating=False,
    ),
    "summarize_watchdog_recommendation": MCPToolSpec(
        name="summarize_watchdog_recommendation",
        description=(
            "Explain triggered watch alerts, summarize price history, and recommend buy/wait "
            "(strictly advisory; never authorizes checkout or payments)."
        ),
        input_model=SummarizeWatchdogToolInput,
        output_model=WatchdogRecommendationResponse,
        handler=summarize_watchdog_recommendation_tool,
        mutating=False,
    ),
    "create_watch_rule": MCPToolSpec(
        name="create_watch_rule",
        description=(
            "Create a price-drop or restock watch alert rule (alert only; never authorizes "
            "purchases or auto-order mandates)."
        ),
        input_model=WatchRuleCreateRequest,
        output_model=WatchRuleRead,
        handler=create_watch_rule_tool,
        mutating=True,
    ),
    "ondc_search_offers": MCPToolSpec(
        name="ondc_search_offers",
        description=(
            "Search ONDC Beckn network sellers for normalized INR offers and delivery terms "
            "(discovery only; never reserves inventory, confirms orders, or initiates payment)."
        ),
        input_model=OndcSearchOffersToolInput,
        output_model=OndcSearchResponse,
        handler=ondc_search_offers_tool,
        mutating=False,
    ),
    "ondc_explain_transaction": MCPToolSpec(
        name="ondc_explain_transaction",
        description=(
            "Inspect an ONDC Beckn transaction's lifecycle state, quotes, signed protocol "
            "messages, and seller fulfillment statuses (user-ownership validated)."
        ),
        input_model=OndcExplainTransactionToolInput,
        output_model=OndcTransactionDetailResponse,
        handler=ondc_explain_transaction_tool,
        mutating=False,
    ),
    "ondc_network_health": MCPToolSpec(
        name="ondc_network_health",
        description=(
            "Inspect ONDC Beckn Buyer App protocol version, Ed25519 signing status, "
            "and simulator vs sandbox connectivity disclosure."
        ),
        input_model=OndcNetworkHealthToolInput,
        output_model=OndcNetworkHealthResponse,
        handler=ondc_network_health_tool,
        mutating=False,
    ),
}


async def invoke_mcp_tool(
    session: AsyncSession,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    search_engine: HybridSearchEngine | None = None,
    checkout_service: CheckoutExecutionService | None = None,
    post_purchase_service: PostPurchaseService | None = None,
) -> tuple[dict[str, Any], int]:
    """Validate arguments with Pydantic, execute tool, and return JSON + latency ms."""
    import time

    spec = MCP_TOOL_REGISTRY.get(tool_name)
    if spec is None:
        raise AppError(f"Unknown tool '{tool_name}'.", error_code="UNKNOWN_TOOL")

    validated_input = spec.input_model.model_validate(arguments)
    started = time.perf_counter()
    if tool_name == "search_catalog":
        output = await search_catalog(session, validated_input, search_engine=search_engine)
    elif tool_name == "visual_product_search":
        output = await visual_product_search_tool(
            session, validated_input, search_engine=search_engine
        )
    elif tool_name == "validate_checkout":
        output = await validate_checkout_tool(
            session, validated_input, checkout_service=checkout_service
        )
    elif tool_name == "create_checkout_session":
        output = await create_checkout_session_tool(
            session, validated_input, checkout_service=checkout_service
        )
    elif tool_name == "get_checkout_session":
        output = await get_checkout_session_tool(
            session, validated_input, checkout_service=checkout_service
        )
    elif tool_name == "confirm_checkout":
        output = await confirm_checkout_tool(
            session, validated_input, checkout_service=checkout_service
        )
    elif tool_name == "get_payment_status":
        output = await get_payment_status_tool(
            session, validated_input, checkout_service=checkout_service
        )
    elif tool_name in {
        "track_order",
        "check_cancellation_eligibility",
        "request_order_cancellation",
        "check_return_eligibility",
        "get_return_status",
        "request_exchange",
        "get_refund_status",
        "create_grievance",
        "get_grievance_status",
        "escalate_to_human_support",
    }:
        output = await spec.handler(
            session, validated_input, post_purchase_service=post_purchase_service
        )
    else:
        output = await spec.handler(session, validated_input)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return output.model_dump(mode="json"), duration_ms
