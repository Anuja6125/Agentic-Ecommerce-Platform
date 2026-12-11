from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"
_LOCAL_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Typed application settings loaded exclusively from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV), str(_LOCAL_ENV)),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = Field(default="Agentic Commerce Platform")
    app_version: str = Field(default="0.1.0")
    app_env: Literal["development", "staging", "production", "test"] = Field(default="development")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(default="INFO")
    aws_region: str = Field(default="ap-south-1")

    backend_host: str = Field(default="0.0.0.0")
    backend_port: int = Field(default=8000, ge=1, le=65535)
    api_v1_prefix: str = Field(default="/api/v1")

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    database_url: str = Field(
        default="postgresql+asyncpg://agentic_user:change_me_local_dev@localhost:5432/agentic_commerce"
    )
    db_ssl_mode: Literal["disable", "require"] = Field(default="disable")
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    s3_media_bucket: str = Field(default="")
    s3_media_prefix: str = Field(default="uploads/")

    redis_url: str = Field(default="redis://localhost:6379/0")
    redis_key_prefix: str = Field(default="agentic_commerce")

    litellm_default_model: str = Field(default="")
    litellm_fallback_models: Annotated[list[str], NoDecode] = Field(default_factory=list)
    openai_api_key: str = Field(default="")
    anthropic_api_key: str = Field(default="")
    gemini_api_key: str = Field(default="")
    qwen_api_key: str = Field(default="")
    qwen_api_base: str = Field(default="https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    llm_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    llm_temperature: float = Field(default=0.2, ge=0.0, le=1.5)

    embedding_model: str = Field(default="")
    embedding_timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)

    typesense_url: str = Field(default="")
    typesense_api_key: str = Field(default="")
    typesense_collection: str = Field(default="products")
    typesense_timeout_seconds: float = Field(default=2.0, ge=0.5, le=15.0)

    checkout_snapshot_ttl_seconds: int = Field(default=900, ge=30, le=7200)
    inventory_reservation_ttl_seconds: int = Field(default=900, ge=30, le=7200)
    payment_sandbox_enabled: bool = Field(default=True)

    refund_auto_approve_limit_inr: float = Field(default=5000.00, ge=0.0)
    refund_abuse_max_count_30d: int = Field(default=3, ge=1, le=50)
    default_return_window_days: int = Field(default=7, ge=1, le=90)
    internal_tracking_api_key: str = Field(default="demo-internal-tracking-key")
    sandbox_payment_webhook_secret: str = Field(default="demo-sandbox-webhook-secret")

    # Step 7: Autonomous Operations & Governance Limits
    ops_api_key: str = Field(default="demo-ops-admin-key")
    ops_max_retries: int = Field(default=3, ge=0, le=10)
    ops_execution_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    catalog_price_anomaly_threshold_pct: float = Field(default=30.0, ge=5.0, le=90.0)
    growth_daily_spend_cap_inr: float = Field(default=25000.00, ge=0.0)
    growth_min_contribution_margin_pct: float = Field(default=15.0, ge=0.0, le=90.0)
    growth_max_discount_per_order_inr: float = Field(default=1000.00, ge=0.0)
    growth_max_discount_per_customer_inr: float = Field(default=2000.00, ge=0.0)
    finance_daily_refund_limit_inr: float = Field(default=50000.00, ge=0.0)
    finance_daily_coupon_limit_inr: float = Field(default=25000.00, ge=0.0)

    # Step 8: Indic Voice & Multimodal Discovery
    asr_provider: Literal["auto", "sarvam", "bhashini", "local_demo"] = Field(default="auto")
    tts_provider: Literal["auto", "sarvam", "bhashini", "local_demo"] = Field(default="auto")
    vision_provider: Literal["auto", "litellm_vision", "local_demo"] = Field(default="auto")
    sarvam_api_key: str = Field(default="")
    sarvam_api_base: str = Field(default="https://api.sarvam.ai")
    bhashini_api_key: str = Field(default="")
    bhashini_user_id: str = Field(default="")
    bhashini_api_base: str = Field(default="https://dhruva-api.bhashini.gov.in")
    vision_model: str = Field(default="")
    voice_max_audio_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=25 * 1024 * 1024)
    voice_max_audio_duration_seconds: float = Field(default=60.0, ge=1.0, le=300.0)
    image_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=25 * 1024 * 1024)
    image_max_dimension_px: int = Field(default=4096, ge=64, le=12000)
    media_retention_seconds: int = Field(default=900, ge=10, le=86400)
    voice_provider_timeout_seconds: float = Field(default=15.0, ge=0.1, le=120.0)
    voice_rate_limit_per_minute: int = Field(default=60, ge=1, le=1000)

    # Step 10: Autonomous Price-Drop & Restock Watchdogs
    watchdog_enabled: bool = Field(default=True)
    watchdog_poll_interval_seconds: int = Field(default=30, ge=2, le=3600)
    watchdog_lease_seconds: int = Field(default=60, ge=5, le=600)
    watchdog_max_rules_per_user: int = Field(default=25, ge=1, le=200)
    watchdog_max_retries: int = Field(default=3, ge=0, le=10)
    watchdog_batch_size: int = Field(default=50, ge=1, le=500)
    auto_order_payment_auth_enabled: bool = Field(default=False)

    # Step 11: ONDC Beckn Buyer App Connector (never hardcode prod secrets/endpoints)
    ondc_env: Literal["simulator", "sandbox", "production"] = Field(default="simulator")
    ondc_protocol_version: str = Field(default="1.2.0")
    ondc_domain: str = Field(default="ONDC:RET10")
    ondc_country: str = Field(default="IND")
    ondc_default_city: str = Field(default="std:080")
    ondc_bap_id: str = Field(default="buyer-app.agentic-commerce.local")
    ondc_bap_uri: str = Field(default="http://127.0.0.1:8000/api/v1/ondc/callbacks")
    ondc_subscriber_unique_key_id: str = Field(default="bap-key-v1")
    ondc_signing_private_key_b64: str = Field(default="")
    ondc_signing_public_key_b64: str = Field(default="")
    ondc_gateway_url: str = Field(default="")
    ondc_registry_url: str = Field(default="")
    ondc_request_timeout_seconds: float = Field(default=8.0, ge=0.1, le=60.0)
    ondc_max_retries: int = Field(default=3, ge=0, le=10)
    ondc_callback_max_skew_seconds: int = Field(default=300, ge=10, le=3600)
    ondc_signature_ttl_seconds: int = Field(default=300, ge=30, le=3600)

    # Step 12: Native UPI Payment & Settlement Engine (never hardcode live secrets)
    payment_default_provider: Literal["local_sandbox", "razorpay_test", "cashfree_sandbox"] = Field(
        default="local_sandbox"
    )
    razorpay_test_key_id: str = Field(default="")
    razorpay_test_key_secret: str = Field(default="")
    razorpay_webhook_secret: str = Field(default="")
    cashfree_sandbox_app_id: str = Field(default="")
    cashfree_sandbox_secret_key: str = Field(default="")
    cashfree_webhook_secret: str = Field(default="")
    payment_provider_timeout_seconds: float = Field(default=8.0, ge=0.1, le=60.0)
    payment_provider_max_retries: int = Field(default=2, ge=0, le=5)
    upi_intent_expiry_minutes: int = Field(default=10, ge=1, le=60)
    upi_collect_expiry_minutes: int = Field(default=5, ge=1, le=30)
    upi_autopay_enabled: bool = Field(default=False)
    upi_autopay_max_per_order_inr: Decimal = Field(default=Decimal("5000.00"))
    upi_autopay_monthly_cap_inr: Decimal = Field(default=Decimal("15000.00"))

    # Step 16: Demo Session Auth vs Production Auth & API Security Limits
    auth_mode: Literal["demo_jwt", "oidc_jwt"] = Field(default="demo_jwt")
    demo_auth_jwt_secret: str = Field(default="demo-local-jwt-secret-change-in-prod-min32")
    auth_token_ttl_seconds: int = Field(default=28800, ge=300, le=86400)
    require_authenticated_shopper: bool = Field(default=False)
    max_request_body_bytes: int = Field(default=10 * 1024 * 1024, ge=4096, le=50 * 1024 * 1024)
    api_rate_limit_per_minute: int = Field(default=300, ge=5, le=10000)

    @field_validator("cors_origins", "litellm_fallback_models", mode="before")
    @classmethod
    def parse_csv_lists(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def enforce_production_safety(self) -> Settings:
        """Prevent production startup with demo secrets, local simulators, or insecure DB config."""
        if self.app_env != "production":
            return self

        violations: list[str] = []
        db_lower = self.database_url.lower()
        if "change_me_local_dev" in self.database_url:
            violations.append("DATABASE_URL uses default local development password.")
        if any(host in db_lower for host in ("@localhost", "@127.0.0.1", "@postgres:")):
            violations.append("DATABASE_URL points to a local/container host in production.")
        if self.db_ssl_mode != "require":
            violations.append("DB_SSL_MODE must be 'require' in production (AWS RDS TLS).")
        if self.payment_sandbox_enabled or self.payment_default_provider == "local_sandbox":
            violations.append(
                "Local payment sandbox cannot be enabled in production "
                "(set PAYMENT_SANDBOX_ENABLED=false and configure a real PSP)."
            )
        if self.ondc_env == "simulator":
            violations.append("ONDC_ENV cannot be 'simulator' in production.")
        if self.ops_api_key == "demo-ops-admin-key":
            violations.append("OPS_API_KEY cannot use the demo default in production.")
        if self.internal_tracking_api_key == "demo-internal-tracking-key":
            violations.append(
                "INTERNAL_TRACKING_API_KEY cannot use the demo default in production."
            )
        if self.sandbox_payment_webhook_secret == "demo-sandbox-webhook-secret":
            violations.append(
                "SANDBOX_PAYMENT_WEBHOOK_SECRET cannot use the demo default in production."
            )
        if self.auth_mode == "demo_jwt":
            violations.append("AUTH_MODE cannot be 'demo_jwt' in production; configure 'oidc_jwt'.")
        if self.demo_auth_jwt_secret == "demo-local-jwt-secret-change-in-prod-min32":
            violations.append(
                "DEMO_AUTH_JWT_SECRET cannot use the demo default in production."
            )
        if not self.require_authenticated_shopper:
            violations.append(
                "REQUIRE_AUTHENTICATED_SHOPPER must be true in production."
            )
        if any(
            origin.startswith("http://localhost") or origin.startswith("http://127.0.0.1")
            for origin in self.cors_origins
        ):
            violations.append("CORS_ORIGINS cannot allow localhost origins in production.")

        if violations:
            raise ValueError("Unsafe production configuration blocked: " + "; ".join(violations))
        return self

    @property
    def configured_llm_providers(self) -> list[str]:
        providers: list[str] = []
        if self.openai_api_key:
            providers.append("openai")
        if self.gemini_api_key:
            providers.append("gemini")
        if self.qwen_api_key:
            providers.append("qwen")
        if self.anthropic_api_key:
            providers.append("anthropic")
        return providers

    @property
    def has_llm_provider_configured(self) -> bool:
        return bool(self.litellm_default_model and self.configured_llm_providers)

    @property
    def has_embedding_provider_configured(self) -> bool:
        return bool(self.embedding_model and self.configured_llm_providers)

    @property
    def has_typesense_configured(self) -> bool:
        return bool(self.typesense_url and self.typesense_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
