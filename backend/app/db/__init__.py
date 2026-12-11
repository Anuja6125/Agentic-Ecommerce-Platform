"""SQLAlchemy metadata registry importing every domain ORM model for Alembic."""

from app.db.base import Base
from app.domains.agents.models import (
    AgentDefinition,
    AgentExecution,
    AgentExecutionStep,
    AgentToolCall,
    ConversationMessage,
    ConversationSession,
)
from app.domains.autonomous_ops.models import (
    CatalogQualityReport,
    FinanceReconciliationBatch,
    FinanceReconciliationItem,
    FraudRiskFinding,
    GrowthCampaign,
    GrowthCampaignEvent,
    MerchantOnboardingJob,
    OperationsApproval,
    OperationsControl,
    OperationsIncident,
    OperationsRemediationAction,
)
from app.domains.cart.models import (
    AppliedCoupon,
    Cart,
    CartItem,
    CartMutationIdempotency,
    Coupon,
    CouponRedemption,
)
from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductAttribute,
    ProductCategory,
    ProductImage,
    ProductPrice,
    ProductReview,
    ProductVariant,
)
from app.domains.checkout.models import (
    CheckoutSession,
    CheckoutStateEvent,
    InventoryReservation,
)
from app.domains.merchants.models import Merchant, MerchantIntegration, MerchantSetting
from app.domains.ondc.models import (
    OndcDeadLetter,
    OndcProtocolMessage,
    OndcTransaction,
)
from app.domains.operations.models import (
    AuditLog,
    CatalogImportJob,
    MerchantOnboardingRequest,
    Notification,
    PriceAlert,
    SupportTicket,
    SystemEvent,
)
from app.domains.orders.models import (
    MerchantFulfillmentGroup,
    Order,
    OrderItem,
    OrderStatusHistory,
    RefundRequest,
    Return,
    Shipment,
)
from app.domains.payments.models import (
    Payment,
    PaymentLedgerEvent,
    PaymentTransaction,
    PaymentWebhook,
    Refund,
    SettlementException,
    SettlementImportBatch,
    SettlementRecord,
)
from app.domains.post_purchase.models import (
    GrievanceCase,
    GrievanceEvent,
    OrderTrackingEvent,
)
from app.domains.users.models import (
    User,
    UserAddress,
    UserConsent,
    UserPreference,
    UserProfile,
)
from app.domains.voice_multimodal.models import (
    MultimodalMediaRecord,
    VoiceSessionMetadata,
)
from app.domains.watchdog.models import (
    PriceHistorySnapshot,
    WatchdogPollRun,
    WatchRuleEvent,
)

__all__ = [
    "Base",
    # Users
    "User",
    "UserProfile",
    "UserAddress",
    "UserPreference",
    "UserConsent",
    # Merchants
    "Merchant",
    "MerchantIntegration",
    "MerchantSetting",
    # Catalog
    "ProductCategory",
    "Product",
    "ProductVariant",
    "ProductImage",
    "ProductAttribute",
    "ProductReview",
    "ProductPrice",
    "Inventory",
    # Cart
    "Coupon",
    "CouponRedemption",
    "CartMutationIdempotency",
    "Cart",
    "CartItem",
    "AppliedCoupon",
    # Checkout
    "CheckoutSession",
    "InventoryReservation",
    "CheckoutStateEvent",
    # Orders
    "Order",
    "OrderItem",
    "OrderStatusHistory",
    "Shipment",
    "MerchantFulfillmentGroup",
    "Return",
    "RefundRequest",
    # Payments
    "Payment",
    "PaymentLedgerEvent",
    "PaymentTransaction",
    "PaymentWebhook",
    "Refund",
    "SettlementException",
    "SettlementImportBatch",
    "SettlementRecord",
    # Post-Purchase & ONDC IGM
    "OrderTrackingEvent",
    "GrievanceCase",
    "GrievanceEvent",
    # Agents
    "AgentDefinition",
    "ConversationSession",
    "ConversationMessage",
    "AgentExecution",
    "AgentExecutionStep",
    "AgentToolCall",
    # Operations
    "PriceAlert",
    "Notification",
    "SupportTicket",
    "MerchantOnboardingRequest",
    "CatalogImportJob",
    "AuditLog",
    "SystemEvent",
    # Step 7 Autonomous Operations
    "OperationsControl",
    "OperationsApproval",
    "OperationsIncident",
    "OperationsRemediationAction",
    "MerchantOnboardingJob",
    "CatalogQualityReport",
    "GrowthCampaign",
    "GrowthCampaignEvent",
    "FinanceReconciliationBatch",
    "FinanceReconciliationItem",
    "FraudRiskFinding",
    # Step 8 Voice & Multimodal
    "VoiceSessionMetadata",
    "MultimodalMediaRecord",
    # Step 10 Price-Drop & Restock Watchdogs
    "PriceHistorySnapshot",
    "WatchRuleEvent",
    "WatchdogPollRun",
    # Step 11 ONDC Beckn Buyer App Connector
    "OndcTransaction",
    "OndcProtocolMessage",
    "OndcDeadLetter",
]
