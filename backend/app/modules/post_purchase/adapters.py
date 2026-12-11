from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from app.core.config import get_settings
from app.db.base import utc_now

SIMULATED_CARRIER_DISCLAIMER = (
    "Simulated local tracking adapter active; not connected to a live logistics carrier."
)
SIMULATED_REVERSE_PICKUP_DISCLAIMER = (
    "Simulated local reverse-pickup adapter active; no live courier pickup was booked."
)
SIMULATED_IGM_DISCLAIMER = (
    "ONDC IGM-compatible local simulator active; not transmitted to a live ONDC network node."
)
SIMULATED_WHATSAPP_DISCLAIMER = (
    "Simulated local WhatsApp notification adapter active; no live WhatsApp message was sent."
)
SIMULATED_REFUND_DISCLAIMER = (
    "Local sandbox refund adapter active; no real bank, card, or UPI payout was executed."
)


@dataclass(frozen=True)
class SimulatedShipmentPlan:
    carrier_name: str
    tracking_number: str
    tracking_url: str
    estimated_delivery_at: datetime
    simulated: bool
    disclaimer: str


@dataclass(frozen=True)
class SimulatedPickupPlan:
    pickup_tracking_number: str
    carrier_name: str
    scheduled_window: str
    simulated: bool
    disclaimer: str


@dataclass(frozen=True)
class IgmDispatchResult:
    external_igm_id: str
    seller_reference: str
    beckn_issue_payload: dict[str, Any]
    simulated: bool
    disclaimer: str


@dataclass(frozen=True)
class RefundDispatchResult:
    provider_refund_id: str
    status: str
    simulated: bool
    disclaimer: str


@dataclass(frozen=True)
class NotificationDeliveryResult:
    delivered: bool
    provider_message_id: str
    simulated: bool
    disclaimer: str


class ShipmentTrackingAdapter(Protocol):
    """Provider-independent shipment tracking interface."""

    def create_shipment_plan(
        self,
        *,
        order_number: str,
        merchant_slug: str,
        merchant_index: int = 0,
    ) -> SimulatedShipmentPlan: ...

    def build_event_metadata(
        self,
        *,
        event_type: str,
        tracking_number: str | None,
        location: str | None,
    ) -> dict[str, Any]: ...


class ReversePickupAdapter(Protocol):
    """Provider-independent reverse-logistics pickup interface."""

    def schedule_pickup(
        self,
        *,
        return_number: str,
        order_number: str,
    ) -> SimulatedPickupPlan: ...


class OndcIgmAdapter(Protocol):
    """Provider-independent ONDC IGM grievance network adapter interface."""

    def submit_issue(
        self,
        *,
        issue_number: str,
        order_number: str,
        category: str,
        description: str,
        merchant_name: str | None,
        response_due_at: datetime,
        resolution_due_at: datetime,
    ) -> IgmDispatchResult: ...

    def escalate_issue(
        self,
        *,
        issue_number: str,
        external_igm_id: str | None,
        reason: str,
    ) -> dict[str, Any]: ...


class RefundGatewayAdapter(Protocol):
    """Provider-independent refund settlement gateway interface."""

    def initiate_refund(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        idempotency_key: str,
    ) -> RefundDispatchResult: ...

    def sign_webhook_payload(self, payload: dict[str, Any]) -> str: ...

    def verify_webhook_signature(self, payload: dict[str, Any], signature: str) -> bool: ...


class WhatsAppNotificationAdapter(Protocol):
    """Provider-independent WhatsApp notification adapter interface."""

    def send_message(
        self,
        *,
        phone: str,
        title: str,
        body: str,
        dedup_key: str,
    ) -> NotificationDeliveryResult: ...


class LocalTrackingSimulator:
    """Deterministic local carrier simulator; explicitly marked simulated."""

    _CARRIERS = ("SimExpress Logistics", "BharatSim Parcel", "SwiftSim India")

    def create_shipment_plan(
        self,
        *,
        order_number: str,
        merchant_slug: str,
        merchant_index: int = 0,
    ) -> SimulatedShipmentPlan:
        carrier = self._CARRIERS[merchant_index % len(self._CARRIERS)]
        suffix = uuid.uuid4().hex[:8].upper()
        tracking_number = f"SIMTRK-{order_number[-6:].upper()}-{suffix}"
        eta = utc_now() + timedelta(days=3 + (merchant_index % 3))
        return SimulatedShipmentPlan(
            carrier_name=f"{carrier} (Simulated)",
            tracking_number=tracking_number,
            tracking_url=f"/orders?simulated_tracking={tracking_number}",
            estimated_delivery_at=eta,
            simulated=True,
            disclaimer=SIMULATED_CARRIER_DISCLAIMER,
        )

    def build_event_metadata(
        self,
        *,
        event_type: str,
        tracking_number: str | None,
        location: str | None,
    ) -> dict[str, Any]:
        return {
            "adapter": "LocalTrackingSimulator",
            "simulated": True,
            "disclaimer": SIMULATED_CARRIER_DISCLAIMER,
            "tracking_number": tracking_number,
            "event_type": event_type,
            "location": location or "Bengaluru Hub (Simulated)",
        }


class LocalReversePickupSimulator:
    """Deterministic local reverse-pickup simulator; explicitly marked simulated."""

    def schedule_pickup(
        self,
        *,
        return_number: str,
        order_number: str,
    ) -> SimulatedPickupPlan:
        token = uuid.uuid4().hex[:8].upper()
        pickup_awb = f"SIMREV-{return_number[-6:].upper()}-{token}"
        window_start = (utc_now() + timedelta(days=1)).strftime("%Y-%m-%d 10:00-18:00 IST")
        return SimulatedPickupPlan(
            pickup_tracking_number=pickup_awb,
            carrier_name="SimReverse Express (Simulated)",
            scheduled_window=window_start,
            simulated=True,
            disclaimer=SIMULATED_REVERSE_PICKUP_DISCLAIMER,
        )


class LocalOndcIgmSimulator:
    """ONDC IGM Beckn-compatible local simulator. Isolates protocol schema inside adapter."""

    _CATEGORY_TO_ONDC_CODE = {
        "DELAYED_DELIVERY": "FLM02",
        "DAMAGED_PRODUCT": "ITM03",
        "MISSING_ITEM": "ITM01",
        "INCORRECT_PRODUCT": "ITM04",
        "REFUND_DELAY": "PMT02",
        "SELLER_DISPUTE": "ORD03",
        "OTHER": "ORD01",
    }

    def submit_issue(
        self,
        *,
        issue_number: str,
        order_number: str,
        category: str,
        description: str,
        merchant_name: str | None,
        response_due_at: datetime,
        resolution_due_at: datetime,
    ) -> IgmDispatchResult:
        token = uuid.uuid4().hex[:10].upper()
        external_id = f"SIM-IGM-{token}"
        seller_ref = f"SIM-BPP-{token[:6]}"
        ondc_code = self._CATEGORY_TO_ONDC_CODE.get(category, "ORD01")
        payload = {
            "context": {
                "domain": "ONDC:RET10",
                "action": "issue",
                "bap_id": "agentic-commerce-local.sim",
                "bpp_id": seller_ref,
                "message_id": str(uuid.uuid4()),
                "timestamp": utc_now().isoformat(),
                "simulated": True,
            },
            "message": {
                "issue": {
                    "id": external_id,
                    "issue_number": issue_number,
                    "order_number": order_number,
                    "category": "FULFILLMENT" if category == "DELAYED_DELIVERY" else "ITEM",
                    "sub_category": ondc_code,
                    "issue_type": "ISSUE",
                    "status": "OPEN",
                    "description": {"short_desc": description[:120], "long_desc": description},
                    "seller_name": merchant_name or "Marketplace Seller (Simulated)",
                    "expected_response_time": response_due_at.isoformat(),
                    "expected_resolution_time": resolution_due_at.isoformat(),
                }
            },
            "disclaimer": SIMULATED_IGM_DISCLAIMER,
        }
        return IgmDispatchResult(
            external_igm_id=external_id,
            seller_reference=seller_ref,
            beckn_issue_payload=payload,
            simulated=True,
            disclaimer=SIMULATED_IGM_DISCLAIMER,
        )

    def escalate_issue(
        self,
        *,
        issue_number: str,
        external_igm_id: str | None,
        reason: str,
    ) -> dict[str, Any]:
        return {
            "context": {
                "action": "issue",
                "issue_type": "GRIEVANCE",
                "timestamp": utc_now().isoformat(),
                "simulated": True,
            },
            "message": {
                "issue_id": external_igm_id or issue_number,
                "escalation_level": "ODR_GRO_SIMULATED",
                "reason": reason,
            },
            "disclaimer": SIMULATED_IGM_DISCLAIMER,
        }


class LocalSandboxRefundAdapter:
    """Deterministic local sandbox refund adapter with HMAC-SHA256 webhook signing."""

    def __init__(self, webhook_secret: str | None = None) -> None:
        self._webhook_secret = webhook_secret or get_settings().sandbox_payment_webhook_secret

    def initiate_refund(
        self,
        *,
        payment_reference: str,
        amount_inr: Decimal,
        idempotency_key: str,
    ) -> RefundDispatchResult:
        digest = hashlib.sha256(
            f"{payment_reference}:{amount_inr:.2f}:{idempotency_key}".encode()
        ).hexdigest()[:14]
        return RefundDispatchResult(
            provider_refund_id=f"rfnd_sim_{digest}",
            status="PROCESSING",
            simulated=True,
            disclaimer=SIMULATED_REFUND_DISCLAIMER,
        )

    def sign_webhook_payload(self, payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
        return hmac.new(self._webhook_secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, payload: dict[str, Any], signature: str) -> bool:
        expected = self.sign_webhook_payload(payload)
        return hmac.compare_digest(expected, signature.strip())


class LocalNotificationSimulator:
    """Simulated local WhatsApp notification sender; explicitly marked simulated."""

    def send_message(
        self,
        *,
        phone: str,
        title: str,
        body: str,
        dedup_key: str,
    ) -> NotificationDeliveryResult:
        digest = hashlib.sha256(f"{phone}:{dedup_key}".encode()).hexdigest()[:12]
        return NotificationDeliveryResult(
            delivered=True,
            provider_message_id=f"sim_wa_{digest}",
            simulated=True,
            disclaimer=SIMULATED_WHATSAPP_DISCLAIMER,
        )
