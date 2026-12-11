from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.auth_router import router as auth_router
from app.core.config import Settings, get_settings
from app.core.container import build_module_container
from app.core.database import DatabaseManager
from app.core.errors import register_exception_handlers
from app.core.health import router as health_router
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import RedisManager
from app.domains.cart.router import router as db_cart_router
from app.domains.catalog.router import router as db_products_router
from app.domains.merchants.router import router as db_merchants_router
from app.domains.orders.router import router as db_orders_router
from app.domains.users.router import router as db_users_router
from app.modules.autonomous_ops.catalog_agent import CatalogMerchantOnboardingAgentService
from app.modules.autonomous_ops.finance_agent import FinanceFraudSentinelService
from app.modules.autonomous_ops.framework import AutonomousOpsFramework
from app.modules.autonomous_ops.growth_agent import GrowthMarginAgentService
from app.modules.autonomous_ops.ops_graph import AutonomousOpsLangGraph
from app.modules.autonomous_ops.router import (
    ops_catalog_router,
    ops_core_router,
    ops_finance_router,
    ops_growth_router,
)
from app.modules.autonomous_ops.sre_agent import SreDevOpsAgentService
from app.modules.commerce_execution_mcp import router as commerce_mcp_router
from app.modules.guardrail_cart_ledger import router as cart_ledger_router
from app.modules.guardrail_cart_ledger.checkout_router import router as checkout_router
from app.modules.guardrail_cart_ledger.checkout_service import CheckoutExecutionService
from app.modules.guardrail_cart_ledger.checkout_validator import CheckoutValidationEngine
from app.modules.hybrid_catalog_search import router as catalog_router
from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
from app.modules.hybrid_catalog_search.ingestion import CatalogIngestionService
from app.modules.hybrid_catalog_search.search_engine import HybridSearchEngine
from app.modules.hybrid_catalog_search.typesense_client import TypesenseSearchAdapter
from app.modules.indic_voice_multimodal import router as multimodal_router
from app.modules.indic_voice_multimodal.pipeline import VoiceMultimodalPipelineService
from app.modules.indic_voice_multimodal.voice_router import voice_router
from app.modules.multi_agent_orchestrator import router as orchestrator_router
from app.modules.multi_agent_orchestrator.agents_router import router as agents_router
from app.modules.multi_agent_orchestrator.graph import MultiAgentCommerceEngine
from app.modules.multi_agent_orchestrator.llm import LiteLLMGateway
from app.modules.omnichannel_gateway import router as gateway_router
from app.modules.ondc_beckn.router import build_ondc_router
from app.modules.ondc_beckn.service import OndcBuyerAppService
from app.modules.payment_settlement import router as payments_router
from app.modules.payment_settlement.sandbox_adapter import LocalSandboxPaymentAdapter
from app.modules.payment_settlement.upi_engine import UpiPaymentSettlementEngine
from app.modules.post_purchase.router import refunds_router as post_purchase_refunds_router
from app.modules.post_purchase.router import router as post_purchase_router
from app.modules.post_purchase.service import PostPurchaseService
from app.modules.user_memory import router as memory_router
from app.modules.watchdog.router import router as watchdog_router
from app.modules.watchdog.service import PriceRestockWatchdogService
from app.modules.watchdog.worker import WatchdogBackgroundWorker

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {
        "name": "Health & Diagnostics",
        "description": (
            "Liveness, readiness (PostgreSQL + pgvector + Redis), and module registry."
        ),
    },
    {
        "name": "1. Omnichannel Gateway & Session",
        "description": "Channel ingress and Redis-backed conversational session envelopes.",
    },
    {
        "name": "2. Indic Voice & Multimodal Pipeline",
        "description": (
            "Indic script detection, code-mixed normalization, and voice/image pipelines."
        ),
    },
    {
        "name": "3. Multi-Agent Orchestrator",
        "description": "LangGraph state machine topology and LiteLLM provider abstraction.",
    },
    {
        "name": "4. User Memory & Preference Engine",
        "description": "DPDP-aligned user preferences and pgvector memory boundaries.",
    },
    {
        "name": "5. Hybrid Catalog & Search Engine",
        "description": (
            "Hybrid pgvector semantic + lexical search planning and catalog normalization."
        ),
    },
    {
        "name": "6. Commerce Execution & MCP Hub",
        "description": (
            "Typed Model Context Protocol (MCP) tool registry for merchant integrations."
        ),
    },
    {
        "name": "7. Deterministic Guardrail & Cart Ledger",
        "description": "Non-LLM deterministic validation rules for universal multi-merchant carts.",
    },
    {
        "name": "8. Payment & Settlement Engine",
        "description": "UPI VPA validation, idempotent payment rails, and settlement contracts.",
    },
]


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or get_settings()
    configure_logging(active_settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        db_manager = DatabaseManager(active_settings)
        redis_manager = RedisManager(active_settings)
        container = build_module_container(active_settings, redis_manager)
        embedding_provider = EmbeddingProvider(active_settings, redis_manager=redis_manager)
        typesense_adapter = TypesenseSearchAdapter(active_settings)
        hybrid_search_engine = HybridSearchEngine(
            embedding_provider=embedding_provider,
            typesense_adapter=typesense_adapter,
        )
        voice_multimodal_service = VoiceMultimodalPipelineService(
            settings=active_settings,
            hybrid_search_engine=hybrid_search_engine,
        )
        catalog_ingestion_service = CatalogIngestionService(
            embedding_provider=embedding_provider,
        )
        checkout_service = CheckoutExecutionService(
            settings=active_settings,
            validator=CheckoutValidationEngine(),
            payment_adapter=LocalSandboxPaymentAdapter(),
        )
        upi_payment_engine = UpiPaymentSettlementEngine(
            settings=active_settings,
            checkout_service=checkout_service,
        )
        post_purchase_service = PostPurchaseService()
        ondc_service = OndcBuyerAppService(settings=active_settings)
        watchdog_service = PriceRestockWatchdogService(settings=active_settings)
        watchdog_worker = WatchdogBackgroundWorker(
            settings=active_settings,
            db_manager=db_manager,
            service=watchdog_service,
        )
        ops_framework = AutonomousOpsFramework()
        sre_agent_service = SreDevOpsAgentService(ops_framework)
        catalog_ops_service = CatalogMerchantOnboardingAgentService(
            ops_framework, catalog_ingestion_service
        )
        growth_ops_service = GrowthMarginAgentService(ops_framework)
        finance_ops_service = FinanceFraudSentinelService(ops_framework)
        ops_langgraph = AutonomousOpsLangGraph(
            framework=ops_framework,
            sre_service=sre_agent_service,
            catalog_service=catalog_ops_service,
            growth_service=growth_ops_service,
            finance_service=finance_ops_service,
        )
        llm_gateway = LiteLLMGateway(active_settings)
        agent_engine = MultiAgentCommerceEngine(
            llm_gateway=llm_gateway,
            hybrid_search_engine=hybrid_search_engine,
            checkout_service=checkout_service,
            post_purchase_service=post_purchase_service,
        )

        application.state.settings = active_settings
        application.state.db = db_manager
        application.state.redis = redis_manager
        application.state.container = container
        application.state.embedding_provider = embedding_provider
        application.state.hybrid_search_engine = hybrid_search_engine
        application.state.voice_multimodal_service = voice_multimodal_service
        application.state.catalog_ingestion_service = catalog_ingestion_service
        application.state.checkout_service = checkout_service
        application.state.upi_payment_engine = upi_payment_engine
        application.state.post_purchase_service = post_purchase_service
        application.state.ondc_service = ondc_service
        application.state.watchdog_service = watchdog_service
        application.state.watchdog_worker = watchdog_worker
        application.state.ops_framework = ops_framework
        application.state.sre_agent_service = sre_agent_service
        application.state.catalog_ops_service = catalog_ops_service
        application.state.growth_ops_service = growth_ops_service
        application.state.finance_ops_service = finance_ops_service
        application.state.ops_langgraph = ops_langgraph
        application.state.agent_engine = agent_engine

        logger.info(
            "Backend modular monolith initialized with %d modules (env=%s, region=%s)",
            len(container.list_module_descriptors()),
            active_settings.app_env,
            active_settings.aws_region,
        )
        if active_settings.app_env != "test" and active_settings.watchdog_enabled:
            await watchdog_worker.start()

        try:
            yield
        finally:
            await watchdog_worker.stop()
            await redis_manager.close()
            await db_manager.dispose()
            logger.info("Backend connections gracefully closed")

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description=(
            "Modular monolith API foundation for the India Autonomous Agentic Commerce "
            "Platform. Organizes eight independently bounded domain modules prepared for "
            "future microservice extraction on AWS Mumbai (ap-south-1)."
        ),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Request-ID",
            "X-Ops-API-Key",
            "X-Ops-Role",
            "X-Ops-Actor",
            "X-Internal-API-Key",
            "X-Webhook-Signature",
            "X-Razorpay-Signature",
            "X-Refund-Webhook-Signature",
        ],
    )

    register_exception_handlers(app)

    app.include_router(health_router)

    api_v1 = APIRouter(prefix=active_settings.api_v1_prefix)
    api_v1.include_router(auth_router)
    api_v1.include_router(gateway_router)
    api_v1.include_router(multimodal_router)
    api_v1.include_router(voice_router)
    api_v1.include_router(orchestrator_router)
    api_v1.include_router(agents_router)
    api_v1.include_router(memory_router)
    api_v1.include_router(catalog_router)
    api_v1.include_router(commerce_mcp_router)
    api_v1.include_router(cart_ledger_router)
    api_v1.include_router(checkout_router)
    api_v1.include_router(payments_router)
    api_v1.include_router(db_users_router)
    api_v1.include_router(db_merchants_router)
    api_v1.include_router(db_products_router)
    api_v1.include_router(db_cart_router)
    api_v1.include_router(db_orders_router)
    api_v1.include_router(post_purchase_router)
    api_v1.include_router(post_purchase_refunds_router)
    api_v1.include_router(ops_core_router)
    api_v1.include_router(ops_catalog_router)
    api_v1.include_router(ops_growth_router)
    api_v1.include_router(ops_finance_router)
    api_v1.include_router(watchdog_router)
    app.include_router(api_v1)
    app.include_router(build_ondc_router())

    return app


app = create_app()
