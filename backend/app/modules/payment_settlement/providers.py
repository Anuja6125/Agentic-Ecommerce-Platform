from __future__ import annotations

import asyncio
import hashlib
import hmac
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

import httpx

from app.core.config import Settings
from app.modules.payment_settlement.sandbox_adapter import SANDBOX_WEBHOOK_SECRET
from app.modules.payment_settlement.upi_schemas import (
    PaymentProviderCapabilityRead,
    PaymentProviderId,
    UpiSimulationFaults,
)


class PaymentProviderUnavailableError(RuntimeError):
    """Raised when a configured payment provider is unreachable, unconfigured, or timed out."""

    def __init__(self, provider_id: str, message: str, *, timed_out: bool = False) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.timed_out = timed_out


@dataclass(frozen=True)
class ProviderUpiIntentResult:
    provider_id: PaymentProviderId
    db_provider_code: str
    provider_order_id: str
    provider_payment_id: str
    intent_uri: str
    payment_link: str | None
    status: str
    expires_at: datetime
    is_sandbox: bool
    raw_metadata: dict[str, Any]


@dataclass(frozen=True)
class ProviderUpiCollectResult:
    provider_id: PaymentProviderId
    db_provider_code: str
    provider_order_id: str
    provider_payment_id: str
    status: str
    expires_at: datetime
    is_sandbox: bool
    raw_metadata: dict[str, Any]


@dataclass(frozen=True)
class ProviderPaymentStatusResult:
    provider_id: PaymentProviderId
    provider_payment_id: str
    status: str
    amount_inr: Decimal | None
    currency: str
    is_sandbox: bool
    raw_metadata: dict[str, Any]


@dataclass(frozen=True)
class ProviderRefundResult:
    provider_id: PaymentProviderId
    provider_refund_id: str
    status: str  # PROCESSING until provider confirmation / webhook
    amount_inr: Decimal
    currency: str
    is_sandbox: bool
    raw_metadata: dict[str, Any]


class PaymentProvider(Protocol):
    """Provider-agnostic payment gateway interface for Native UPI & Settlement Engine."""

    @property
    def provider_id(self) -> PaymentProviderId: ...

    @property
    def db_provider_code(self) -> str: ...

    @property
    def is_sandbox(self) -> bool: ...

    def capabilities(self) -> PaymentProviderCapabilityRead: ...

    async def health_check(self) -> PaymentProviderCapabilityRead: ...

    async def create_upi_intent(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        upi_app: str,
        expiry_minutes: int,
        return_url: str | None,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiIntentResult: ...

    async def create_upi_collect(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        vpa_masked: str,
        expiry_minutes: int,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiCollectResult: ...

    async def get_payment_status(
        self,
        *,
        provider_payment_id: str,
        current_local_status: str,
        amount_inr: Decimal,
        expires_at: datetime | None,
    ) -> ProviderPaymentStatusResult: ...

    def compute_webhook_signature(self, raw_body: bytes) -> str: ...

    def verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool: ...

    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_inr: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> ProviderRefundResult: ...


def mask_upi_vpa(raw_vpa: str) -> str:
    """Mask UPI VPA local-part before persisting or displaying (never stores PINs)."""
    cleaned = raw_vpa.strip().lower()
    if "@" not in cleaned:
        return "***"
    local, handle = cleaned.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "***" if local else "***"
    else:
        masked_local = f"{local[:2]}***{local[-1]}"
    return f"{masked_local}@{handle}"


class LocalSandboxUpiProvider:
    """Deterministic local UPI simulator extending LocalSandboxPaymentAdapter.

    DISCLOSURE: Never connects to live NPCI/UPI rails or initiates real money transfers.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def provider_id(self) -> PaymentProviderId:
        return "local_sandbox"

    @property
    def db_provider_code(self) -> str:
        return "DEMO"

    @property
    def is_sandbox(self) -> bool:
        return True

    def capabilities(self) -> PaymentProviderCapabilityRead:
        return PaymentProviderCapabilityRead(
            provider_id="local_sandbox",
            display_name="Local UPI Sandbox Simulator",
            db_provider_code="DEMO",
            is_sandbox=True,
            credentials_configured=True,
            health_status="HEALTHY",
            health_detail="Local deterministic UPI sandbox active (zero real-money execution).",
            upi_intent=True,
            upi_collect=True,
            rupay_credit_card_on_upi=False,
            rupay_cc_disclosure=(
                "Unsupported in local simulator. RuPay Credit Card on UPI requires a live/sandbox "
                "provider-hosted tokenized checkout flow; raw card credentials are never accepted."
            ),
            upi_autopay=False,
            autopay_disclosure=(
                "Disabled (`upi_autopay_enabled=False`, `auto_order_payment_auth_enabled=False`). "
                "Local simulator never fabricates NPCI UPI AutoPay mandates."
            ),
            refunds=True,
            settlement_reports=True,
            supported_upi_apps=["GPAY", "PHONEPE", "PAYTM", "BHIM", "ANY"],
            mode_disclosure=(
                "LOCAL SIMULATOR ONLY — Simulated UPI Intent, UPI Collect, HMAC-SHA256 webhooks, "
                "refunds, and settlement reports (NOT live NPCI, Razorpay, or Cashfree)."
            ),
        )

    async def health_check(self) -> PaymentProviderCapabilityRead:
        return self.capabilities()

    def _check_faults(self, faults: UpiSimulationFaults | None) -> None:
        if faults and faults.provider_timeout:
            raise PaymentProviderUnavailableError(
                self.provider_id,
                "Simulated UPI sandbox provider timed out.",
                timed_out=True,
            )
        if faults and faults.provider_unavailable:
            raise PaymentProviderUnavailableError(
                self.provider_id,
                "Simulated UPI sandbox provider is temporarily unavailable (503).",
                timed_out=False,
            )

    async def create_upi_intent(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        upi_app: str,
        expiry_minutes: int,
        return_url: str | None,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiIntentResult:
        self._check_faults(faults)
        now = datetime.now(UTC)
        expires_at = (
            now - timedelta(seconds=5)
            if (faults and faults.force_expiry_immediately)
            else now + timedelta(minutes=expiry_minutes)
        )
        provider_order_id = f"sbx_upi_ord_{uuid.uuid4().hex[:12]}"
        provider_payment_id = f"sbx_upi_pay_{uuid.uuid4().hex[:12]}"
        params = urllib.parse.urlencode(
            {
                "pa": "agenticcommerce.sandbox@okaxis",
                "pn": "Agentic Commerce Sandbox",
                "tr": payment_reference,
                "tn": f"Order payment {payment_reference} (SIMULATED)",
                "am": f"{amount_inr:.2f}",
                "cu": "INR",
                "mode": "04",
            }
        )
        scheme_prefix = {
            "GPAY": "tez://upi/pay",
            "PHONEPE": "phonepe://pay",
            "PAYTM": "paytmmp://pay",
            "BHIM": "bhim://upi/pay",
        }.get(upi_app.upper(), "upi://pay")
        intent_uri = f"{scheme_prefix}?{params}"
        return ProviderUpiIntentResult(
            provider_id="local_sandbox",
            db_provider_code="DEMO",
            provider_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            intent_uri=intent_uri,
            payment_link=return_url
            or f"http://localhost:3000/checkout?upi_ref={payment_reference}",
            status="PENDING",
            expires_at=expires_at,
            is_sandbox=True,
            raw_metadata={
                "sandbox_mode": True,
                "upi_flow": "UPI_INTENT",
                "upi_app": upi_app,
                "disclaimer": "Simulated UPI Intent URI — not a live NPCI payment request.",
            },
        )

    async def create_upi_collect(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        vpa_masked: str,
        expiry_minutes: int,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiCollectResult:
        self._check_faults(faults)
        now = datetime.now(UTC)
        expires_at = (
            now - timedelta(seconds=5)
            if (faults and faults.force_expiry_immediately)
            else now + timedelta(minutes=expiry_minutes)
        )
        return ProviderUpiCollectResult(
            provider_id="local_sandbox",
            db_provider_code="DEMO",
            provider_order_id=f"sbx_col_ord_{uuid.uuid4().hex[:12]}",
            provider_payment_id=f"sbx_col_pay_{uuid.uuid4().hex[:12]}",
            status="PENDING",
            expires_at=expires_at,
            is_sandbox=True,
            raw_metadata={
                "sandbox_mode": True,
                "upi_flow": "UPI_COLLECT",
                "vpa_masked": vpa_masked,
                "disclaimer": "Simulated UPI Collect request — no UPI PIN requested or stored.",
            },
        )

    async def get_payment_status(
        self,
        *,
        provider_payment_id: str,
        current_local_status: str,
        amount_inr: Decimal,
        expires_at: datetime | None,
    ) -> ProviderPaymentStatusResult:
        now = datetime.now(UTC)
        effective_status = current_local_status
        if (
            current_local_status in {"INITIATED", "PENDING"}
            and expires_at is not None
            and expires_at <= now
        ):
            effective_status = "EXPIRED"
        return ProviderPaymentStatusResult(
            provider_id="local_sandbox",
            provider_payment_id=provider_payment_id,
            status=effective_status,
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={"source": "local_sandbox_poll", "checked_at": now.isoformat()},
        )

    def compute_webhook_signature(self, raw_body: bytes) -> str:
        return hmac.new(
            SANDBOX_WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()

    def verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool:
        if not signature:
            return False
        expected = self.compute_webhook_signature(raw_body)
        return hmac.compare_digest(expected, signature.strip())

    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_inr: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> ProviderRefundResult:
        return ProviderRefundResult(
            provider_id="local_sandbox",
            provider_refund_id=f"sbx_rfnd_{uuid.uuid4().hex[:12]}",
            status="PROCESSING",
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={
                "sandbox_mode": True,
                "provider_payment_id": provider_payment_id,
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
        )


class RazorpayTestPaymentProvider:
    """Razorpay Test-Mode adapter (activates ONLY when rzp_test_* credentials are configured).

    Strictly refuses `rzp_live_*` production keys so real-money payments can never be triggered.
    """

    BASE_URL = "https://api.razorpay.com/v1"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def provider_id(self) -> PaymentProviderId:
        return "razorpay_test"

    @property
    def db_provider_code(self) -> str:
        return "RAZORPAY"

    @property
    def is_sandbox(self) -> bool:
        return True

    @property
    def is_configured(self) -> bool:
        key_id = self._settings.razorpay_test_key_id.strip()
        secret = self._settings.razorpay_test_key_secret.strip()
        return bool(key_id.startswith("rzp_test_") and secret)

    def _guard_live_key(self) -> None:
        key_id = self._settings.razorpay_test_key_id.strip()
        if key_id.startswith("rzp_live_"):
            raise PaymentProviderUnavailableError(
                self.provider_id,
                "Production Razorpay key (rzp_live_*) is strictly prohibited in Step 12.",
            )

    def capabilities(self) -> PaymentProviderCapabilityRead:
        configured = self.is_configured
        return PaymentProviderCapabilityRead(
            provider_id="razorpay_test",
            display_name="Razorpay Test Mode",
            db_provider_code="RAZORPAY",
            is_sandbox=True,
            credentials_configured=configured,
            health_status="HEALTHY" if configured else "UNCONFIGURED",
            health_detail=(
                "Razorpay test credentials configured (rzp_test_*)."
                if configured
                else "RAZORPAY_TEST_KEY_ID (rzp_test_*) and RAZORPAY_TEST_KEY_SECRET not set."
            ),
            upi_intent=configured,
            upi_collect=configured,
            rupay_credit_card_on_upi=False,
            rupay_cc_disclosure=(
                "Supported only via Razorpay hosted/tokenized Checkout widget in live merchant "
                "accounts; disabled in backend direct API to avoid raw card handling."
            ),
            upi_autopay=False,
            autopay_disclosure=(
                "UPI AutoPay e-Mandate requires explicit Razorpay Subscription/Token auth flow "
                "and remains disabled (`upi_autopay_enabled=False`)."
            ),
            refunds=configured,
            settlement_reports=configured,
            supported_upi_apps=["GPAY", "PHONEPE", "PAYTM", "BHIM"] if configured else [],
            mode_disclosure=(
                "Razorpay Test Mode active."
                if configured
                else "UNCONFIGURED — set RAZORPAY_TEST_KEY_ID (rzp_test_*) and secret to enable."
            ),
        )

    async def health_check(self) -> PaymentProviderCapabilityRead:
        self._guard_live_key()
        cap = self.capabilities()
        if not cap.credentials_configured:
            return cap
        try:
            async with httpx.AsyncClient(
                timeout=self._settings.payment_provider_timeout_seconds
            ) as client:
                resp = await client.get(
                    f"{self.BASE_URL}/orders?count=1",
                    auth=(
                        self._settings.razorpay_test_key_id,
                        self._settings.razorpay_test_key_secret,
                    ),
                )
            if resp.status_code < 500:
                return cap
            return cap.model_copy(
                update={"health_status": "DEGRADED", "health_detail": f"HTTP {resp.status_code}"}
            )
        except Exception as exc:
            return cap.model_copy(
                update={"health_status": "UNAVAILABLE", "health_detail": str(exc)}
            )

    def _require_configured(self) -> None:
        self._guard_live_key()
        if not self.is_configured:
            raise PaymentProviderUnavailableError(
                self.provider_id,
                "Razorpay test credentials (rzp_test_*) are not configured.",
            )

    async def create_upi_intent(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        upi_app: str,
        expiry_minutes: int,
        return_url: str | None,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiIntentResult:
        self._require_configured()
        paise = int((amount_inr * 100).to_integral_value())
        async with httpx.AsyncClient(
            timeout=self._settings.payment_provider_timeout_seconds
        ) as client:
            resp = await client.post(
                f"{self.BASE_URL}/orders",
                auth=(
                    self._settings.razorpay_test_key_id,
                    self._settings.razorpay_test_key_secret,
                ),
                json={
                    "amount": paise,
                    "currency": "INR",
                    "receipt": payment_reference,
                    "notes": {"upi_flow": "UPI_INTENT", "upi_app": upi_app},
                },
            )
        if resp.status_code >= 400:
            raise PaymentProviderUnavailableError(
                self.provider_id, f"Razorpay order creation failed (HTTP {resp.status_code})."
            )
        data = resp.json()
        rzp_order_id = str(data["id"])
        return ProviderUpiIntentResult(
            provider_id="razorpay_test",
            db_provider_code="RAZORPAY",
            provider_order_id=rzp_order_id,
            provider_payment_id=f"rzp_pending_{rzp_order_id}",
            intent_uri=f"upi://pay?tr={rzp_order_id}&am={amount_inr:.2f}&cu=INR",
            payment_link=return_url,
            status="PENDING",
            expires_at=datetime.now(UTC) + timedelta(minutes=expiry_minutes),
            is_sandbox=True,
            raw_metadata={"razorpay_order_id": rzp_order_id, "test_mode": True},
        )

    async def create_upi_collect(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        vpa_masked: str,
        expiry_minutes: int,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiCollectResult:
        intent = await self.create_upi_intent(
            payment_reference=payment_reference,
            amount_inr=amount_inr,
            upi_app="ANY",
            expiry_minutes=expiry_minutes,
            return_url=None,
            faults=faults,
        )
        return ProviderUpiCollectResult(
            provider_id="razorpay_test",
            db_provider_code="RAZORPAY",
            provider_order_id=intent.provider_order_id,
            provider_payment_id=intent.provider_payment_id,
            status="PENDING",
            expires_at=intent.expires_at,
            is_sandbox=True,
            raw_metadata={"razorpay_order_id": intent.provider_order_id, "vpa_masked": vpa_masked},
        )

    async def get_payment_status(
        self,
        *,
        provider_payment_id: str,
        current_local_status: str,
        amount_inr: Decimal,
        expires_at: datetime | None,
    ) -> ProviderPaymentStatusResult:
        self._require_configured()
        return ProviderPaymentStatusResult(
            provider_id="razorpay_test",
            provider_payment_id=provider_payment_id,
            status=current_local_status,
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={"provider": "razorpay_test"},
        )

    def compute_webhook_signature(self, raw_body: bytes) -> str:
        secret = self._settings.razorpay_webhook_secret.strip()
        if not secret:
            raise PaymentProviderUnavailableError(
                self.provider_id, "RAZORPAY_WEBHOOK_SECRET is not configured."
            )
        return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool:
        secret = self._settings.razorpay_webhook_secret.strip()
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.strip())

    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_inr: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> ProviderRefundResult:
        self._require_configured()
        paise = int((amount_inr * 100).to_integral_value())
        async with httpx.AsyncClient(
            timeout=self._settings.payment_provider_timeout_seconds
        ) as client:
            resp = await client.post(
                f"{self.BASE_URL}/payments/{provider_payment_id}/refund",
                auth=(
                    self._settings.razorpay_test_key_id,
                    self._settings.razorpay_test_key_secret,
                ),
                json={"amount": paise, "notes": {"reason": reason, "idem": idempotency_key}},
            )
        if resp.status_code >= 400:
            raise PaymentProviderUnavailableError(
                self.provider_id, f"Razorpay refund failed (HTTP {resp.status_code})."
            )
        data = resp.json()
        return ProviderRefundResult(
            provider_id="razorpay_test",
            provider_refund_id=str(data.get("id", f"rzp_rfnd_{uuid.uuid4().hex[:10]}")),
            status="PROCESSING",
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={"razorpay_refund": data},
        )


class CashfreeSandboxPaymentProvider:
    """Cashfree Sandbox adapter (activates ONLY when CASHFREE_SANDBOX_* credentials are set)."""

    BASE_URL = "https://sandbox.cashfree.com/pg"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def provider_id(self) -> PaymentProviderId:
        return "cashfree_sandbox"

    @property
    def db_provider_code(self) -> str:
        return "CASHFREE"

    @property
    def is_sandbox(self) -> bool:
        return True

    @property
    def is_configured(self) -> bool:
        return bool(
            self._settings.cashfree_sandbox_app_id.strip()
            and self._settings.cashfree_sandbox_secret_key.strip()
        )

    def capabilities(self) -> PaymentProviderCapabilityRead:
        configured = self.is_configured
        return PaymentProviderCapabilityRead(
            provider_id="cashfree_sandbox",
            display_name="Cashfree Payment Gateway Sandbox",
            db_provider_code="CASHFREE",
            is_sandbox=True,
            credentials_configured=configured,
            health_status="HEALTHY" if configured else "UNCONFIGURED",
            health_detail=(
                "Cashfree sandbox credentials configured."
                if configured
                else "CASHFREE_SANDBOX_APP_ID and CASHFREE_SANDBOX_SECRET_KEY not set."
            ),
            upi_intent=configured,
            upi_collect=configured,
            rupay_credit_card_on_upi=False,
            rupay_cc_disclosure=(
                "RuPay Credit Card on UPI is only available through provider-hosted tokenized "
                "checkout where enabled; disabled in direct server API."
            ),
            upi_autopay=False,
            autopay_disclosure=(
                "Cashfree Subscriptions/AutoPay requires explicit mandate registration and "
                "remains disabled (`upi_autopay_enabled=False`)."
            ),
            refunds=configured,
            settlement_reports=configured,
            supported_upi_apps=["GPAY", "PHONEPE", "PAYTM", "BHIM"] if configured else [],
            mode_disclosure=(
                "Cashfree Sandbox active."
                if configured
                else "UNCONFIGURED — set CASHFREE_SANDBOX_APP_ID & SECRET_KEY to enable."
            ),
        )

    async def health_check(self) -> PaymentProviderCapabilityRead:
        return self.capabilities()

    def _require_configured(self) -> None:
        if not self.is_configured:
            raise PaymentProviderUnavailableError(
                self.provider_id,
                "Cashfree sandbox credentials are not configured.",
            )

    async def create_upi_intent(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        upi_app: str,
        expiry_minutes: int,
        return_url: str | None,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiIntentResult:
        self._require_configured()
        async with httpx.AsyncClient(
            timeout=self._settings.payment_provider_timeout_seconds
        ) as client:
            resp = await client.post(
                f"{self.BASE_URL}/orders",
                headers={
                    "x-client-id": self._settings.cashfree_sandbox_app_id,
                    "x-client-secret": self._settings.cashfree_sandbox_secret_key,
                    "x-api-version": "2023-08-01",
                },
                json={
                    "order_id": payment_reference,
                    "order_amount": float(amount_inr),
                    "order_currency": "INR",
                    "customer_details": {
                        "customer_id": f"cust_{payment_reference[-8:]}",
                        "customer_phone": "9999999999",
                    },
                },
            )
        if resp.status_code >= 400:
            raise PaymentProviderUnavailableError(
                self.provider_id, f"Cashfree sandbox order failed (HTTP {resp.status_code})."
            )
        data = resp.json()
        cf_order_id = str(data.get("cf_order_id", payment_reference))
        return ProviderUpiIntentResult(
            provider_id="cashfree_sandbox",
            db_provider_code="CASHFREE",
            provider_order_id=cf_order_id,
            provider_payment_id=f"cf_pay_{cf_order_id}",
            intent_uri=f"upi://pay?tr={cf_order_id}&am={amount_inr:.2f}&cu=INR",
            payment_link=return_url,
            status="PENDING",
            expires_at=datetime.now(UTC) + timedelta(minutes=expiry_minutes),
            is_sandbox=True,
            raw_metadata={"cf_order_id": cf_order_id, "sandbox": True},
        )

    async def create_upi_collect(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        vpa_masked: str,
        expiry_minutes: int,
        faults: UpiSimulationFaults | None = None,
    ) -> ProviderUpiCollectResult:
        intent = await self.create_upi_intent(
            payment_reference=payment_reference,
            amount_inr=amount_inr,
            upi_app="ANY",
            expiry_minutes=expiry_minutes,
            return_url=None,
            faults=faults,
        )
        return ProviderUpiCollectResult(
            provider_id="cashfree_sandbox",
            db_provider_code="CASHFREE",
            provider_order_id=intent.provider_order_id,
            provider_payment_id=intent.provider_payment_id,
            status="PENDING",
            expires_at=intent.expires_at,
            is_sandbox=True,
            raw_metadata={"cf_order_id": intent.provider_order_id, "vpa_masked": vpa_masked},
        )

    async def get_payment_status(
        self,
        *,
        provider_payment_id: str,
        current_local_status: str,
        amount_inr: Decimal,
        expires_at: datetime | None,
    ) -> ProviderPaymentStatusResult:
        self._require_configured()
        return ProviderPaymentStatusResult(
            provider_id="cashfree_sandbox",
            provider_payment_id=provider_payment_id,
            status=current_local_status,
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={"provider": "cashfree_sandbox"},
        )

    def compute_webhook_signature(self, raw_body: bytes) -> str:
        secret = self._settings.cashfree_webhook_secret.strip()
        if not secret:
            raise PaymentProviderUnavailableError(
                self.provider_id, "CASHFREE_WEBHOOK_SECRET is not configured."
            )
        return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool:
        secret = self._settings.cashfree_webhook_secret.strip()
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.strip())

    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_inr: Decimal,
        reason: str,
        idempotency_key: str,
    ) -> ProviderRefundResult:
        self._require_configured()
        return ProviderRefundResult(
            provider_id="cashfree_sandbox",
            provider_refund_id=f"cf_rfnd_{uuid.uuid4().hex[:12]}",
            status="PROCESSING",
            amount_inr=amount_inr,
            currency="INR",
            is_sandbox=True,
            raw_metadata={"provider_payment_id": provider_payment_id, "reason": reason},
        )


class PaymentProviderRegistry:
    """Configuration-driven payment provider registry with bounded retries and health discovery."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._providers: dict[PaymentProviderId, PaymentProvider] = {
            "local_sandbox": LocalSandboxUpiProvider(settings),
            "razorpay_test": RazorpayTestPaymentProvider(settings),
            "cashfree_sandbox": CashfreeSandboxPaymentProvider(settings),
        }

    def get(self, provider_id: PaymentProviderId | None = None) -> PaymentProvider:
        target = provider_id or self._settings.payment_default_provider
        provider = self._providers.get(target)
        if provider is None:
            raise PaymentProviderUnavailableError(str(target), f"Unknown provider '{target}'.")
        return provider

    def resolve_from_db_code(self, db_code: str) -> PaymentProvider:
        mapping: dict[str, PaymentProviderId] = {
            "DEMO": "local_sandbox",
            "RAZORPAY": "razorpay_test",
            "CASHFREE": "cashfree_sandbox",
        }
        return self.get(mapping.get(db_code.upper(), "local_sandbox"))

    async def list_capabilities(self) -> list[PaymentProviderCapabilityRead]:
        results: list[PaymentProviderCapabilityRead] = []
        for provider in self._providers.values():
            results.append(await provider.health_check())
        return results

    async def execute_with_retry(self, coro_factory: Any) -> Any:
        """Retry transient provider timeouts with bounded exponential backoff."""
        max_retries = self._settings.payment_provider_max_retries
        attempt = 0
        while True:
            try:
                return await coro_factory()
            except PaymentProviderUnavailableError as exc:
                if not exc.timed_out or attempt >= max_retries:
                    raise
                attempt += 1
                await asyncio.sleep(min(0.015 * (2 ** (attempt - 1)), 0.3))
            except httpx.TimeoutException as exc:
                if attempt >= max_retries:
                    raise PaymentProviderUnavailableError(
                        self._settings.payment_default_provider,
                        f"Payment provider timed out after {max_retries} retries.",
                        timed_out=True,
                    ) from exc
                attempt += 1
                await asyncio.sleep(min(0.015 * (2 ** (attempt - 1)), 0.3))
