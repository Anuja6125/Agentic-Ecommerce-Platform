from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.core.errors import GuardrailViolationError
from app.domains.catalog.models import Inventory, ProductPrice
from app.domains.merchants.models import Merchant, MerchantSetting
from app.domains.ondc.models import OndcDeadLetter, OndcProtocolMessage, OndcTransaction
from app.domains.operations.models import AuditLog
from app.domains.orders.models import (
    MerchantFulfillmentGroup,
    Order,
    OrderItem,
    OrderStatusHistory,
    Shipment,
)
from app.domains.payments.models import Payment, PaymentTransaction
from app.domains.users.models import User, UserAddress
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    calculate_item_gst,
    calculate_merchant_shipping,
    quantize_inr,
)
from app.modules.ondc_beckn.beckn_schemas import (
    BecknAckMessage,
    BecknAckResponse,
    BecknAckStatus,
    BecknCallbackAction,
    BecknCallbackEnvelope,
    BecknContext,
    BecknError,
    OndcCancelRequest,
    OndcCancelResponse,
    OndcConfirmRequest,
    OndcConfirmResponse,
    OndcDeadLetterRead,
    OndcInitRequest,
    OndcInitResponse,
    OndcNetworkHealthResponse,
    OndcNormalizedOffer,
    OndcProtocolMessageRead,
    OndcSearchRequest,
    OndcSearchResponse,
    OndcSelectRequest,
    OndcSelectResponse,
    OndcSellerQuoteRead,
    OndcStatusRequest,
    OndcStatusResponse,
    OndcTransactionDetailResponse,
    OndcTransactionSummaryRead,
    OndcUpdateRequest,
    OndcUpdateResponse,
)
from app.modules.ondc_beckn.signing import (
    create_beckn_authorization_header,
    derive_deterministic_keypair,
    parse_beckn_authorization_header,
    redact_sensitive_payload,
    verify_beckn_authorization_header,
)
from app.modules.ondc_beckn.simulator import (
    DeterministicBecknSimulator,
    SimulatedSellerTimeoutError,
)

# Strict Beckn transaction lifecycle state machine
ALLOWED_ONDC_TRANSITIONS: dict[str, set[str]] = {
    "SEARCH_SENT": {"SEARCH_RECEIVED", "FAILED", "PARTIALLY_FAILED"},
    "SEARCH_RECEIVED": {"SEARCH_RECEIVED", "SELECT_SENT", "FAILED"},
    "SELECT_SENT": {"SELECT_RECEIVED", "PARTIALLY_FAILED", "FAILED"},
    "SELECT_RECEIVED": {"SELECT_RECEIVED", "SELECT_SENT", "INIT_SENT", "FAILED"},
    "INIT_SENT": {"INIT_RECEIVED", "PARTIALLY_FAILED", "FAILED"},
    "INIT_RECEIVED": {"INIT_RECEIVED", "INIT_SENT", "CONFIRM_SENT", "FAILED"},
    "CONFIRM_SENT": {"CONFIRM_RECEIVED", "PARTIALLY_FAILED", "FAILED"},
    "CONFIRM_RECEIVED": {
        "CONFIRM_RECEIVED",
        "STATUS_CHECKED",
        "UPDATE_SENT",
        "CANCELLED",
        "PARTIALLY_FAILED",
    },
    "STATUS_CHECKED": {"STATUS_CHECKED", "UPDATE_SENT", "CANCELLED"},
    "UPDATE_SENT": {"UPDATE_SENT", "STATUS_CHECKED", "CANCELLED"},
    "PARTIALLY_FAILED": {
        "SELECT_SENT",
        "INIT_SENT",
        "CONFIRM_SENT",
        "CONFIRM_RECEIVED",
        "STATUS_CHECKED",
        "UPDATE_SENT",
        "CANCELLED",
        "FAILED",
    },
    "CANCELLED": {"CANCELLED", "STATUS_CHECKED"},
    "FAILED": {"FAILED"},
}

CALLBACK_REQUIRED_STATES: dict[str, set[str]] = {
    "on_search": {"SEARCH_SENT", "SEARCH_RECEIVED", "PARTIALLY_FAILED"},
    "on_select": {"SELECT_SENT", "SELECT_RECEIVED", "PARTIALLY_FAILED"},
    "on_init": {"INIT_SENT", "INIT_RECEIVED", "PARTIALLY_FAILED"},
    "on_confirm": {"CONFIRM_SENT", "CONFIRM_RECEIVED", "PARTIALLY_FAILED"},
    "on_status": {
        "CONFIRM_RECEIVED",
        "STATUS_CHECKED",
        "UPDATE_SENT",
        "CANCELLED",
        "PARTIALLY_FAILED",
    },
    "on_cancel": {
        "CONFIRM_RECEIVED",
        "STATUS_CHECKED",
        "UPDATE_SENT",
        "CANCELLED",
        "PARTIALLY_FAILED",
    },
    "on_update": {"CONFIRM_RECEIVED", "STATUS_CHECKED", "UPDATE_SENT", "PARTIALLY_FAILED"},
}

ONDC_FULFILLMENT_TO_FG_STATUS: dict[str, str] = {
    "Pending": "CONFIRMED",
    "Packed": "PACKED",
    "Agent-assigned": "PROCESSING",
    "Order-picked-up": "DISPATCHED",
    "Out-for-delivery": "OUT_FOR_DELIVERY",
    "Order-delivered": "DELIVERED",
    "Cancelled": "CANCELLED",
}

ONDC_FULFILLMENT_TO_SHIPMENT_STATUS: dict[str, str] = {
    "Pending": "PENDING",
    "Packed": "PACKED",
    "Agent-assigned": "PACKED",
    "Order-picked-up": "DISPATCHED",
    "Out-for-delivery": "OUT_FOR_DELIVERY",
    "Order-delivered": "DELIVERED",
    "Cancelled": "FAILED",
}

ONDC_FULFILLMENT_TO_ITEM_STATUS: dict[str, str] = {
    "Pending": "CONFIRMED",
    "Packed": "PROCESSING",
    "Agent-assigned": "PROCESSING",
    "Order-picked-up": "SHIPPED",
    "Out-for-delivery": "OUT_FOR_DELIVERY",
    "Order-delivered": "DELIVERED",
    "Cancelled": "CANCELLED",
}

SIMULATOR_DISCLOSURE = (
    "LOCAL BECKN SIMULATOR ACTIVE: Sellers are deterministic local ONDC simulator "
    "participants backed by seeded PostgreSQL merchants with real RFC 8032 Ed25519 + "
    "BLAKE-512 signing. This is NOT connected to the live ONDC production or staging network."
)


class OndcOwnershipError(PermissionError):
    """Raised when a user tries to access or mutate another user's ONDC transaction."""


class OndcStateError(ValueError):
    """Raised when an invalid Beckn lifecycle transition or business rule violation occurs."""


class OndcNotFoundError(LookupError):
    """Raised when a requested ONDC transaction or seller entity does not exist."""


class OndcBuyerAppService:
    """Modular ONDC Beckn v1.2.0 Buyer App (BAP) Connector & Orchestration Service."""

    def __init__(
        self,
        settings: Settings,
        simulator: DeterministicBecknSimulator | None = None,
    ) -> None:
        self._settings = settings
        self.simulator = simulator or DeterministicBecknSimulator()
        if settings.ondc_signing_private_key_b64 and settings.ondc_signing_public_key_b64:
            self._bap_private_key_b64 = settings.ondc_signing_private_key_b64
            self._bap_public_key_b64 = settings.ondc_signing_public_key_b64
            self._bap_key_from_env = True
        else:
            sk_b64, pk_b64 = derive_deterministic_keypair(
                f"{settings.ondc_bap_id}:{settings.ondc_subscriber_unique_key_id}"
            )
            self._bap_private_key_b64 = sk_b64
            self._bap_public_key_b64 = pk_b64
            self._bap_key_from_env = False
        self.simulator.register_public_key(
            settings.ondc_bap_id,
            settings.ondc_subscriber_unique_key_id,
            self._bap_public_key_b64,
        )

    @property
    def is_simulated(self) -> bool:
        return self._settings.ondc_env == "simulator" or not (
            self._settings.ondc_gateway_url and self._bap_key_from_env
        )

    @property
    def disclosure(self) -> str:
        if self.is_simulated:
            return SIMULATOR_DISCLOSURE
        return (
            f"ONDC {self._settings.ondc_env.upper()} mode configured against "
            f"{self._settings.ondc_gateway_url}."
        )

    def _iso_now(self) -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    def _build_context(
        self,
        *,
        action: str,
        transaction_id: str,
        message_id: str,
        domain: str | None = None,
        city: str | None = None,
        bpp_id: str | None = None,
        bpp_uri: str | None = None,
    ) -> BecknContext:
        return BecknContext(
            domain=domain or self._settings.ondc_domain,
            country=self._settings.ondc_country,
            city=city or self._settings.ondc_default_city,
            action=action,  # type: ignore[arg-type]
            core_version=self._settings.ondc_protocol_version,
            bap_id=self._settings.ondc_bap_id,
            bap_uri=self._settings.ondc_bap_uri,
            bpp_id=bpp_id,
            bpp_uri=bpp_uri,
            transaction_id=transaction_id,
            message_id=message_id,
            timestamp=self._iso_now(),
            ttl="PT30S",
        )

    def sign_outbound_payload(self, payload: dict[str, Any]) -> tuple[bytes, str]:
        """Serialize and sign an outbound Beckn request using Ed25519 + BLAKE2b-512."""
        raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        header = create_beckn_authorization_header(
            raw_body=raw_body,
            subscriber_id=self._settings.ondc_bap_id,
            unique_key_id=self._settings.ondc_subscriber_unique_key_id,
            private_key_b64=self._bap_private_key_b64,
            ttl_seconds=self._settings.ondc_signature_ttl_seconds,
        )
        return raw_body, header

    def _transition_state(self, tx: OndcTransaction, target_state: str) -> None:
        allowed = ALLOWED_ONDC_TRANSITIONS.get(tx.lifecycle_state, set())
        if target_state not in allowed:
            raise OndcStateError(
                f"Invalid ONDC transition from '{tx.lifecycle_state}' to '{target_state}'."
            )
        tx.lifecycle_state = target_state

    async def _require_transaction(
        self,
        session: AsyncSession,
        transaction_id: str,
        user_id: uuid.UUID | None = None,
    ) -> OndcTransaction:
        tx = (
            await session.execute(
                select(OndcTransaction).where(OndcTransaction.transaction_id == transaction_id)
            )
        ).scalar_one_or_none()
        if tx is None:
            raise OndcNotFoundError(f"ONDC transaction '{transaction_id}' not found.")
        if user_id is not None and tx.user_id != user_id:
            raise OndcOwnershipError("User does not own the requested ONDC transaction.")
        return tx

    async def _record_audit(
        self,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: str | None,
        action: str,
        resource_id: str,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                resource_type="ONDC_TRANSACTION",
                resource_id=resource_id,
                before_state=redact_sensitive_payload(before_state) if before_state else None,
                after_state=redact_sensitive_payload(after_state) if after_state else None,
                metadata_json=redact_sensitive_payload(metadata or {}),
            )
        )

    async def _record_dead_letter(
        self,
        session: AsyncSession,
        *,
        transaction_id: str,
        message_id: str | None,
        action: str,
        bpp_id: str | None,
        reason_code: str,
        error_detail: str,
        retry_attempts: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> OndcDeadLetter:
        dlq = OndcDeadLetter(
            transaction_id=transaction_id,
            message_id=message_id,
            action=action,
            bpp_id=bpp_id,
            reason_code=reason_code,
            error_detail=error_detail,
            retry_attempts=retry_attempts,
            resolved=False,
            metadata_json=redact_sensitive_payload(metadata or {}),
        )
        session.add(dlq)
        return dlq

    async def _record_protocol_message(
        self,
        session: AsyncSession,
        *,
        transaction_id: str,
        message_id: str,
        direction: str,
        action: str,
        bpp_id: str | None,
        ack_status: str,
        signature_verified: bool,
        http_status: int | None,
        retry_count: int,
        idempotency_key: str,
        payload_metadata: dict[str, Any],
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> OndcProtocolMessage:
        msg = OndcProtocolMessage(
            transaction_id=transaction_id,
            message_id=message_id,
            direction=direction,
            action=action,
            bpp_id=bpp_id,
            ack_status=ack_status,
            signature_verified=signature_verified,
            http_status=http_status,
            retry_count=retry_count,
            idempotency_key=idempotency_key,
            payload_metadata_json=redact_sensitive_payload(payload_metadata),
            error_code=error_code,
            error_message=error_message,
        )
        session.add(msg)
        return msg

    async def _execute_with_retry(
        self,
        coro_factory: Any,
        *,
        max_retries: int | None = None,
    ) -> tuple[Any, int]:
        """Execute an outbound BPP call with bounded exponential backoff on timeouts."""
        retries = self._settings.ondc_max_retries if max_retries is None else max_retries
        attempt = 0
        while True:
            try:
                result = await coro_factory()
                return result, attempt
            except (SimulatedSellerTimeoutError, httpx.TimeoutException):
                if attempt >= retries:
                    raise
                attempt += 1
                # Bounded exponential backoff (kept short in local simulator for responsiveness)
                backoff = min(0.015 * (2 ** (attempt - 1)), 0.5)
                await asyncio.sleep(backoff)

    @staticmethod
    def _aggregate_parent_order_status(order: Order) -> str:
        """Aggregate parent order status from child MerchantFulfillmentGroups (Step 6/9 rule).

        Never marks overall order DELIVERED until ALL active fulfillment groups are DELIVERED.
        """
        groups = list(order.fulfillment_groups or [])
        if not groups:
            return order.status

        statuses = [g.status for g in groups]
        if all(s == "CANCELLED" for s in statuses):
            return "CANCELLED"
        if all(s in {"REFUNDED", "CANCELLED"} for s in statuses) and any(
            s == "REFUNDED" for s in statuses
        ):
            return "REFUNDED"

        active = [s for s in statuses if s not in {"CANCELLED", "FAILED"}]
        if not active:
            return "CANCELLED"
        if all(s == "DELIVERED" for s in active):
            return "DELIVERED"
        if any(s == "OUT_FOR_DELIVERY" for s in active):
            return "OUT_FOR_DELIVERY"
        if any(s in {"DISPATCHED", "DELIVERED"} for s in active):
            return "SHIPPED"
        if any(s in {"PROCESSING", "PACKED"} for s in active):
            return "PROCESSING"
        return "CONFIRMED"

    # -----------------------------------------------------------------------
    # 1. SEARCH
    # -----------------------------------------------------------------------

    async def search(
        self,
        session: AsyncSession,
        req: OndcSearchRequest,
    ) -> OndcSearchResponse:
        user = await session.get(User, req.user_id)
        if user is None:
            raise OndcNotFoundError(f"User '{req.user_id}' not found.")

        transaction_id = f"ondc-tx-{uuid.uuid4().hex[:16]}"
        correlation_id = f"corr-{uuid.uuid4().hex[:12]}"
        message_id = f"msg-{uuid.uuid4().hex[:16]}"

        ctx = self._build_context(
            action="search",
            transaction_id=transaction_id,
            message_id=message_id,
            domain=req.domain,
            city=req.city,
        )
        outbound_payload = {
            "context": ctx.model_dump(exclude_none=True),
            "message": {
                "intent": {
                    "item": {"descriptor": {"name": req.query}},
                    "fulfillment": {"type": "Delivery"},
                }
            },
        }
        _, auth_header = self.sign_outbound_payload(outbound_payload)

        tx = OndcTransaction(
            transaction_id=transaction_id,
            user_id=req.user_id,
            correlation_id=correlation_id,
            environment=self._settings.ondc_env,
            domain=req.domain,
            protocol_version=self._settings.ondc_protocol_version,
            city=req.city,
            lifecycle_state="SEARCH_SENT",
            simulated=self.is_simulated,
            offers_json=[],
            selected_quote_json={},
            seller_orders_json={},
        )
        session.add(tx)
        await session.flush()

        await self._record_protocol_message(
            session,
            transaction_id=transaction_id,
            message_id=message_id,
            direction="OUTBOUND",
            action="search",
            bpp_id=None,
            ack_status="ACK",
            signature_verified=True,
            http_status=200,
            retry_count=0,
            idempotency_key=f"out:{transaction_id}:search:{message_id}",
            payload_metadata={
                "query": req.query,
                "city": req.city,
                "domain": req.domain,
                "signed_key_id": (
                    f"{self._settings.ondc_bap_id}|"
                    f"{self._settings.ondc_subscriber_unique_key_id}|ed25519"
                ),
                "authorization": auth_header,  # will be redacted automatically
            },
        )

        # Dispatch to deterministic local Beckn simulator
        packets, failures = await self.simulator.simulate_search(
            session,
            bap_context=ctx,
            query=req.query,
            max_price_inr=req.max_price_inr,
            category=req.category,
            faults=req.simulation,
        )

        # Record timeout/unavailable failures in DLQ
        for fail in failures:
            await self._record_dead_letter(
                session,
                transaction_id=transaction_id,
                message_id=message_id,
                action="search",
                bpp_id=fail.get("bpp_id"),
                reason_code=str(fail.get("reason_code", "SELLER_ERROR")),
                error_detail=str(fail.get("message", "Seller failed on search")),
                retry_attempts=self._settings.ondc_max_retries
                if fail.get("reason_code") == "SELLER_TIMEOUT"
                else 0,
            )

        responded_bpps: set[str] = set()
        for pkt in packets:
            ack = await self.handle_callback(
                session,
                action="on_search",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
            )
            if ack.message.ack.status == "ACK":
                responded_bpps.add(pkt.bpp_id)
            else:
                failures.append(
                    {
                        "bpp_id": pkt.bpp_id,
                        "reason_code": ack.error.code if ack.error else "CALLBACK_REJECTED",
                        "message": ack.error.message if ack.error else "Callback rejected.",
                    }
                )

        if not responded_bpps and failures:
            tx.lifecycle_state = "FAILED"
            tx.last_error = "No ONDC sellers returned valid signed offers."
        elif failures and responded_bpps:
            tx.lifecycle_state = "PARTIALLY_FAILED"

        await self._record_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="ONDC_SEARCH_EXECUTED",
            resource_id=transaction_id,
            after_state={
                "lifecycle_state": tx.lifecycle_state,
                "offer_count": len(tx.offers_json),
                "sellers_responded": len(responded_bpps),
                "sellers_failed": len(failures),
            },
            metadata={"correlation_id": correlation_id, "simulated": tx.simulated},
        )
        await session.flush()

        offers = [OndcNormalizedOffer.model_validate(o) for o in (tx.offers_json or [])]
        return OndcSearchResponse(
            transaction_id=tx.transaction_id,
            correlation_id=tx.correlation_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            environment=tx.environment,
            protocol_version=tx.protocol_version,
            domain=tx.domain,
            simulated=tx.simulated,
            simulation_disclosure=self.disclosure,
            sellers_queried=len(self.simulator.sellers),
            sellers_responded=len(responded_bpps),
            sellers_failed=failures,
            offers=offers,
        )

    # -----------------------------------------------------------------------
    # 2. SELECT (Multi-seller capable + live price/stock revalidation)
    # -----------------------------------------------------------------------

    async def select(
        self,
        session: AsyncSession,
        req: OndcSelectRequest,
    ) -> OndcSelectResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)
        if tx.lifecycle_state not in {"SEARCH_RECEIVED", "SELECT_RECEIVED", "PARTIALLY_FAILED"}:
            raise OndcStateError(
                f"Cannot execute 'select' while transaction is in state '{tx.lifecycle_state}'."
            )

        self._transition_state(tx, "SELECT_SENT")
        message_id = f"msg-{uuid.uuid4().hex[:16]}"

        # Group requested items by seller bpp_id
        by_seller: dict[str, list[dict[str, Any]]] = {}
        for item in req.items:
            by_seller.setdefault(item.bpp_id, []).append(item.model_dump())

        partial_failures: list[dict[str, Any]] = []
        tx.selected_quote_json = {"sellers": {}, "warnings": [], "has_blocking_issues": False}

        for bpp_id, seller_items in by_seller.items():
            seller = self.simulator.get_seller(bpp_id)
            if seller is None:
                partial_failures.append(
                    {
                        "bpp_id": bpp_id,
                        "reason_code": "UNKNOWN_SELLER",
                        "message": f"Unknown ONDC seller '{bpp_id}'.",
                    }
                )
                continue

            ctx = self._build_context(
                action="select",
                transaction_id=tx.transaction_id,
                message_id=message_id,
                domain=tx.domain,
                city=tx.city,
                bpp_id=seller.bpp_id,
                bpp_uri=seller.bpp_uri,
            )
            outbound = {
                "context": ctx.model_dump(exclude_none=True),
                "message": {
                    "order": {
                        "provider": {"id": seller.provider_id},
                        "items": [
                            {
                                "id": it["item_id"],
                                "fulfillment_id": it["fulfillment_id"],
                                "quantity": {"count": it["quantity"]},
                            }
                            for it in seller_items
                        ],
                    }
                },
            }
            _, auth_header = self.sign_outbound_payload(outbound)
            await self._record_protocol_message(
                session,
                transaction_id=tx.transaction_id,
                message_id=message_id,
                direction="OUTBOUND",
                action="select",
                bpp_id=seller.bpp_id,
                ack_status="ACK",
                signature_verified=True,
                http_status=200,
                retry_count=0,
                idempotency_key=f"out:{tx.transaction_id}:select:{seller.bpp_id}:{message_id}",
                payload_metadata={
                    "items_count": len(seller_items),
                    "authorization": auth_header,
                },
            )

            try:
                pkt, retries = await self._execute_with_retry(
                    lambda s=seller, c=ctx, si=seller_items: (
                        self.simulator.simulate_select_for_seller(
                            session,
                            seller=s,
                            bap_context=c,
                            requested_items=si,
                            faults=req.simulation,
                        )
                    )
                )
            except SimulatedSellerTimeoutError as exc:
                await self._record_dead_letter(
                    session,
                    transaction_id=tx.transaction_id,
                    message_id=message_id,
                    action="select",
                    bpp_id=seller.bpp_id,
                    reason_code="SELLER_TIMEOUT",
                    error_detail=str(exc),
                    retry_attempts=self._settings.ondc_max_retries,
                )
                await self._record_protocol_message(
                    session,
                    transaction_id=tx.transaction_id,
                    message_id=f"{message_id}-timeout",
                    direction="INBOUND_CALLBACK",
                    action="on_select",
                    bpp_id=seller.bpp_id,
                    ack_status="TIMEOUT",
                    signature_verified=False,
                    http_status=504,
                    retry_count=self._settings.ondc_max_retries,
                    idempotency_key=(
                        f"timeout:{tx.transaction_id}:on_select:{seller.bpp_id}:{message_id}"
                    ),
                    payload_metadata={"error": str(exc)},
                    error_code="SELLER_TIMEOUT",
                    error_message=str(exc),
                )
                partial_failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": "SELLER_TIMEOUT",
                        "message": str(exc),
                        "retry_attempts": self._settings.ondc_max_retries,
                    }
                )
                continue

            ack = await self.handle_callback(
                session,
                action="on_select",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
                retry_count=retries,
            )
            if ack.message.ack.status != "ACK":
                partial_failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": ack.error.code if ack.error else "SELECT_REJECTED",
                        "message": ack.error.message if ack.error else "Seller select failed.",
                    }
                )

        quote_state = dict(tx.selected_quote_json or {})
        sellers_map: dict[str, dict[str, Any]] = dict(quote_state.get("sellers") or {})
        seller_quotes: list[OndcSellerQuoteRead] = []
        grand_total = Decimal("0.00")
        for s_data in sellers_map.values():
            q = OndcSellerQuoteRead.model_validate(s_data)
            seller_quotes.append(q)
            if q.status == "QUOTED":
                grand_total += q.total_inr
            else:
                partial_failures.append(
                    {
                        "bpp_id": q.bpp_id,
                        "reason_code": "SELLER_SELECT_ERROR",
                        "message": q.error_message or "Seller rejected selection.",
                    }
                )

        grand_total = quantize_inr(grand_total)
        tx.quoted_total_inr = grand_total
        if seller_quotes:
            tx.selected_bpp_id = seller_quotes[0].bpp_id
            tx.selected_bpp_uri = seller_quotes[0].bpp_uri
            tx.selected_provider_id = seller_quotes[0].provider_id

        valid_quotes = [q for q in seller_quotes if q.status == "QUOTED"]
        if not valid_quotes:
            tx.lifecycle_state = "FAILED"
            tx.last_error = "All selected ONDC sellers failed to produce valid quotes."
        elif partial_failures:
            tx.lifecycle_state = "PARTIALLY_FAILED"
        else:
            tx.lifecycle_state = "SELECT_RECEIVED"

        await self._record_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="ONDC_SELECT_EXECUTED",
            resource_id=tx.transaction_id,
            after_state={
                "lifecycle_state": tx.lifecycle_state,
                "quoted_total_inr": str(grand_total),
                "seller_count": len(valid_quotes),
                "partial_failures": len(partial_failures),
            },
        )
        await session.flush()

        return OndcSelectResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            seller_quotes=seller_quotes,
            grand_total_inr=grand_total,
            currency=tx.currency,
            revalidation_warnings=list(quote_state.get("warnings") or []),
            has_blocking_issues=bool(quote_state.get("has_blocking_issues"))
            or (len(valid_quotes) == 0),
            partial_seller_failures=partial_failures,
        )

    # -----------------------------------------------------------------------
    # 3. INIT (Prepares billing/fulfillment terms; NEVER confirms or pays)
    # -----------------------------------------------------------------------

    async def init(
        self,
        session: AsyncSession,
        req: OndcInitRequest,
    ) -> OndcInitResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)
        if tx.lifecycle_state not in {"SELECT_RECEIVED", "INIT_RECEIVED", "PARTIALLY_FAILED"}:
            raise OndcStateError(
                f"Cannot execute 'init' while transaction is in state '{tx.lifecycle_state}'."
            )

        quote_state = dict(tx.selected_quote_json or {})
        sellers_map: dict[str, dict[str, Any]] = dict(quote_state.get("sellers") or {})
        active_quotes = {
            bpp_id: q for bpp_id, q in sellers_map.items() if q.get("status") == "QUOTED"
        }
        if not active_quotes:
            raise OndcStateError("No valid seller quotes available to initialize.")

        if quote_state.get("has_blocking_issues"):
            raise OndcStateError(
                "Cannot initialize ONDC order: blocking stock or pricing validation issues exist."
            )

        # Resolve shipping address snapshot if available
        address_snapshot: dict[str, Any] = {"city": tx.city, "country": "IND"}
        if req.shipping_address_id:
            addr = await session.get(UserAddress, req.shipping_address_id)
            if addr and addr.user_id == req.user_id:
                address_snapshot = {
                    "address_id": str(addr.id),
                    "city": addr.city,
                    "state": addr.state,
                    "postal_code": addr.postal_code,
                    "country": addr.country,
                }

        self._transition_state(tx, "INIT_SENT")
        message_id = f"msg-{uuid.uuid4().hex[:16]}"
        partial_failures: list[dict[str, Any]] = []
        seller_terms: list[dict[str, Any]] = []

        for bpp_id, q_dict in active_quotes.items():
            seller = self.simulator.get_seller(bpp_id)
            if seller is None:
                continue
            ctx = self._build_context(
                action="init",
                transaction_id=tx.transaction_id,
                message_id=message_id,
                domain=tx.domain,
                city=tx.city,
                bpp_id=seller.bpp_id,
                bpp_uri=seller.bpp_uri,
            )
            outbound = {
                "context": ctx.model_dump(exclude_none=True),
                "message": {
                    "order": {
                        "provider": {"id": seller.provider_id},
                        "items": q_dict.get("items", []),
                        "billing": {"address": address_snapshot},
                        "fulfillments": [{"id": f"F-{seller.provider_id}-STD", "type": "Delivery"}],
                    }
                },
            }
            _, auth_header = self.sign_outbound_payload(outbound)
            await self._record_protocol_message(
                session,
                transaction_id=tx.transaction_id,
                message_id=message_id,
                direction="OUTBOUND",
                action="init",
                bpp_id=seller.bpp_id,
                ack_status="ACK",
                signature_verified=True,
                http_status=200,
                retry_count=0,
                idempotency_key=f"out:{tx.transaction_id}:init:{seller.bpp_id}:{message_id}",
                payload_metadata={
                    "quote_ref": q_dict.get("quote_ref"),
                    "payment_method": req.payment_method,
                    "authorization": auth_header,
                },
            )
            try:
                pkt, retries = await self._execute_with_retry(
                    lambda s=seller, c=ctx, qd=q_dict: self.simulator.simulate_init_for_seller(
                        seller=s,
                        bap_context=c,
                        quote_dict=qd,
                        payment_method=req.payment_method,
                        faults=req.simulation,
                    )
                )
            except SimulatedSellerTimeoutError as exc:
                await self._record_dead_letter(
                    session,
                    transaction_id=tx.transaction_id,
                    message_id=message_id,
                    action="init",
                    bpp_id=seller.bpp_id,
                    reason_code="SELLER_TIMEOUT",
                    error_detail=str(exc),
                    retry_attempts=self._settings.ondc_max_retries,
                )
                partial_failures.append(
                    {"bpp_id": seller.bpp_id, "reason_code": "SELLER_TIMEOUT", "message": str(exc)}
                )
                continue

            ack = await self.handle_callback(
                session,
                action="on_init",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
                retry_count=retries,
            )
            if ack.message.ack.status != "ACK":
                partial_failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": ack.error.code if ack.error else "INIT_REJECTED",
                        "message": ack.error.message if ack.error else "Seller init rejected.",
                    }
                )
            else:
                seller_terms.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "provider_id": seller.provider_id,
                        "provider_name": q_dict.get("provider_name"),
                        "quote_ref": q_dict.get("quote_ref"),
                        "total_inr": str(q_dict.get("total_inr")),
                        "payment_collected_by": "BAP",
                        "payment_method": req.payment_method,
                    }
                )

        # Deterministic INR totals across initialized sellers
        subtotal = Decimal("0.00")
        gst_total = Decimal("0.00")
        shipping_total = Decimal("0.00")
        initialized_bpps = {t["bpp_id"] for t in seller_terms}
        for bpp_id in initialized_bpps:
            qd = active_quotes[bpp_id]
            subtotal += Decimal(str(qd["subtotal_inr"]))
            gst_total += Decimal(str(qd["gst_amount_inr"]))
            shipping_total += Decimal(str(qd["shipping_charge_inr"]))

        subtotal = quantize_inr(subtotal)
        gst_total = quantize_inr(gst_total)
        shipping_total = quantize_inr(shipping_total)
        grand_total = quantize_inr(subtotal + gst_total + shipping_total)

        updated_quote = dict(tx.selected_quote_json or {})
        updated_quote["init_summary"] = {
            "subtotal_inr": str(subtotal),
            "gst_amount_inr": str(gst_total),
            "shipping_amount_inr": str(shipping_total),
            "grand_total_inr": str(grand_total),
            "address_snapshot": address_snapshot,
            "payment_method": req.payment_method,
            "initialized_bpps": sorted(initialized_bpps),
            "seller_terms": seller_terms,
        }
        tx.selected_quote_json = updated_quote
        tx.quoted_total_inr = grand_total

        if not initialized_bpps:
            tx.lifecycle_state = "FAILED"
            tx.last_error = "No sellers completed ONDC init."
        elif partial_failures:
            tx.lifecycle_state = "PARTIALLY_FAILED"
        else:
            tx.lifecycle_state = "INIT_RECEIVED"

        await self._record_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="ONDC_INIT_EXECUTED",
            resource_id=tx.transaction_id,
            after_state={
                "lifecycle_state": tx.lifecycle_state,
                "grand_total_inr": str(grand_total),
                "initialized_sellers": sorted(initialized_bpps),
            },
        )
        await session.flush()

        return OndcInitResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            checkout_session_id=tx.checkout_session_id,
            requires_explicit_user_confirmation=True,
            grand_total_inr=grand_total,
            subtotal_inr=subtotal,
            gst_amount_inr=gst_total,
            shipping_amount_inr=shipping_total,
            currency=tx.currency,
            seller_terms=seller_terms,
            partial_seller_failures=partial_failures,
            revalidation_warnings=list(updated_quote.get("warnings") or []),
        )

    # -----------------------------------------------------------------------
    # 4. CONFIRM (Deterministic Guardrail + Sandbox Payment + Order Splitting)
    # -----------------------------------------------------------------------

    async def confirm(
        self,
        session: AsyncSession,
        req: OndcConfirmRequest,
    ) -> OndcConfirmResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)

        # CRITICAL GUARDRAIL: Explicit USER confirmation required; LLM/AGENT/SYSTEM blocked!
        if not req.explicit_user_confirmation or req.confirmation_actor != "USER":
            await self._record_audit(
                session,
                actor_type=req.confirmation_actor,
                actor_id=str(req.user_id),
                action="ONDC_CONFIRM_GUARDRAIL_BLOCKED",
                resource_id=tx.transaction_id,
                metadata={
                    "explicit_user_confirmation": req.explicit_user_confirmation,
                    "confirmation_actor": req.confirmation_actor,
                },
            )
            await session.flush()
            raise GuardrailViolationError(
                "Explicit USER confirmation is required before ONDC order confirmation "
                "and payment initiation. AI agents cannot bypass checkout confirmation.",
                details={
                    "transaction_id": tx.transaction_id,
                    "confirmation_actor": req.confirmation_actor,
                    "explicit_user_confirmation": req.explicit_user_confirmation,
                },
            )

        # Idempotent replay check: return existing order if confirm key already succeeded
        confirm_idem_key = f"out:{tx.transaction_id}:confirm:{req.idempotency_key}"
        existing_confirm_msg = (
            await session.execute(
                select(OndcProtocolMessage).where(
                    OndcProtocolMessage.idempotency_key == confirm_idem_key
                )
            )
        ).scalar_one_or_none()
        if existing_confirm_msg is not None:
            order = await self._load_order_with_groups(session, tx.order_id)
            payment = (
                await session.execute(
                    select(Payment).where(
                        Payment.idempotency_key
                        == f"ondc-pay:{tx.transaction_id}:{req.idempotency_key}"
                    )
                )
            ).scalar_one_or_none()
            return OndcConfirmResponse(
                transaction_id=tx.transaction_id,
                message_id=existing_confirm_msg.message_id,
                lifecycle_state=tx.lifecycle_state,
                simulated=tx.simulated,
                idempotent_replay=True,
                order_id=order.id if order else None,
                order_number=order.order_number if order else None,
                order_status=order.status if order else None,
                payment_id=payment.id if payment else None,
                payment_status=payment.status if payment else None,
                payable_amount_inr=tx.quoted_total_inr or Decimal("0.00"),
                currency=tx.currency,
                fulfillment_groups=self._serialize_fulfillment_groups(order, tx),
            )

        if tx.lifecycle_state not in {"INIT_RECEIVED", "PARTIALLY_FAILED"}:
            raise OndcStateError(
                f"Cannot execute 'confirm' while transaction is in state '{tx.lifecycle_state}'."
            )

        quote_state = dict(tx.selected_quote_json or {})
        init_summary = dict(quote_state.get("init_summary") or {})
        initialized_bpps: list[str] = list(init_summary.get("initialized_bpps") or [])
        sellers_map: dict[str, dict[str, Any]] = dict(quote_state.get("sellers") or {})
        if not initialized_bpps:
            raise OndcStateError("ONDC transaction must complete 'init' before 'confirm'.")

        # Live PostgreSQL price & inventory revalidation before payment/confirm!
        reval_errors: list[str] = []
        for bpp_id in initialized_bpps:
            q_dict = sellers_map.get(bpp_id, {})
            merchant_id_str = q_dict.get("merchant_id")
            if not merchant_id_str:
                continue
            merchant_uuid = uuid.UUID(merchant_id_str)
            for item in q_dict.get("items", []):
                var_uuid = uuid.UUID(str(item["item_id"]))
                qty = int(item["quantity"])
                expected_unit = quantize_inr(Decimal(str(item["unit_price_inr"])))
                live_row = (
                    await session.execute(
                        select(ProductPrice, Inventory)
                        .join(
                            Inventory,
                            (Inventory.product_variant_id == ProductPrice.product_variant_id)
                            & (Inventory.merchant_id == ProductPrice.merchant_id),
                        )
                        .where(
                            ProductPrice.product_variant_id == var_uuid,
                            ProductPrice.merchant_id == merchant_uuid,
                        )
                    )
                ).first()
                if live_row is None:
                    reval_errors.append(f"Seller {bpp_id} item {var_uuid} no longer listed.")
                    continue
                live_price, live_inv = live_row
                live_avail = live_inv.available_quantity
                if live_avail < qty:
                    reval_errors.append(
                        f"Insufficient live stock for item {var_uuid} "
                        f"(requested {qty}, available {live_avail})."
                    )
                if quantize_inr(live_price.selling_price) != expected_unit:
                    live_p = quantize_inr(live_price.selling_price)
                    reval_errors.append(
                        f"Live price changed for item {var_uuid} "
                        f"(quoted ₹{expected_unit} vs live ₹{live_p})."
                    )
        if reval_errors:
            raise OndcStateError(
                "Checkout revalidation blocked ONDC confirm: " + "; ".join(reval_errors)
            )

        payable_total = quantize_inr(Decimal(str(init_summary.get("grand_total_inr", "0.00"))))

        # Simulate sandbox payment capture (no real UPI/card gateway or raw credentials!)
        payment_ref = f"SIM-ONDC-PAY-{uuid.uuid4().hex[:12].upper()}"
        if req.simulate_payment_outcome != "SUCCESS":
            raise OndcStateError(
                f"Sandbox payment outcome was '{req.simulate_payment_outcome}'; "
                "ONDC order confirmation halted without creating an order."
            )

        self._transition_state(tx, "CONFIRM_SENT")
        message_id = f"msg-{uuid.uuid4().hex[:16]}"
        await self._record_protocol_message(
            session,
            transaction_id=tx.transaction_id,
            message_id=message_id,
            direction="OUTBOUND",
            action="confirm",
            bpp_id=initialized_bpps[0] if len(initialized_bpps) == 1 else None,
            ack_status="ACK",
            signature_verified=True,
            http_status=200,
            retry_count=0,
            idempotency_key=confirm_idem_key,
            payload_metadata={
                "initialized_bpps": initialized_bpps,
                "payable_total_inr": str(payable_total),
                "payment_method": req.payment_method,
                "explicit_user_confirmation": True,
            },
        )

        # Persist confirm context so async on_confirm callbacks materialize Order safely
        seller_orders_map = dict(tx.seller_orders_json or {})
        seller_orders_map["_confirm_context"] = {
            "idempotency_key": req.idempotency_key,
            "payment_ref": payment_ref,
            "payment_method": req.payment_method,
            "payable_total_inr": str(payable_total),
        }
        tx.seller_orders_json = seller_orders_map

        deferred_callbacks: list[dict[str, Any]] = []
        partial_failures: list[dict[str, Any]] = []

        for idx, bpp_id in enumerate(initialized_bpps, start=1):
            seller = self.simulator.get_seller(bpp_id)
            q_dict = sellers_map.get(bpp_id, {})
            if seller is None:
                continue
            seller_order_ref = f"ONDC-{tx.transaction_id[-8:].upper()}-S{idx}"
            ctx = self._build_context(
                action="confirm",
                transaction_id=tx.transaction_id,
                message_id=message_id,
                domain=tx.domain,
                city=tx.city,
                bpp_id=seller.bpp_id,
                bpp_uri=seller.bpp_uri,
            )
            try:
                pkt, retries = await self._execute_with_retry(
                    lambda s=seller, c=ctx, sor=seller_order_ref, qd=q_dict: (
                        self.simulator.simulate_confirm_for_seller(
                            seller=s,
                            bap_context=c,
                            seller_order_ref=sor,
                            quote_dict=qd,
                            payment_ref=payment_ref,
                            faults=req.simulation,
                        )
                    )
                )
            except SimulatedSellerTimeoutError as exc:
                await self._record_dead_letter(
                    session,
                    transaction_id=tx.transaction_id,
                    message_id=message_id,
                    action="confirm",
                    bpp_id=seller.bpp_id,
                    reason_code="SELLER_TIMEOUT",
                    error_detail=str(exc),
                    retry_attempts=self._settings.ondc_max_retries,
                )
                partial_failures.append(
                    {"bpp_id": seller.bpp_id, "reason_code": "SELLER_TIMEOUT", "message": str(exc)}
                )
                continue

            if req.simulation and req.simulation.defer_callback:
                deferred_callbacks.append(
                    {
                        "action": "on_confirm",
                        "bpp_id": pkt.bpp_id,
                        "authorization": pkt.authorization_header,
                        "raw_body_text": pkt.raw_body.decode("utf-8"),
                        "payload": pkt.payload,
                    }
                )
                continue

            ack = await self.handle_callback(
                session,
                action="on_confirm",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
                retry_count=retries,
            )
            if ack.message.ack.status != "ACK":
                partial_failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": ack.error.code if ack.error else "CONFIRM_REJECTED",
                        "message": ack.error.message if ack.error else "Seller confirm failed.",
                    }
                )

        if partial_failures and tx.order_id is not None:
            tx.lifecycle_state = "PARTIALLY_FAILED"
        elif partial_failures and tx.order_id is None and not deferred_callbacks:
            tx.lifecycle_state = "FAILED"

        order = await self._load_order_with_groups(session, tx.order_id)
        payment = (
            await session.execute(
                select(Payment).where(
                    Payment.idempotency_key == f"ondc-pay:{tx.transaction_id}:{req.idempotency_key}"
                )
            )
        ).scalar_one_or_none()

        await self._record_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="ONDC_CONFIRM_EXECUTED",
            resource_id=tx.transaction_id,
            after_state={
                "lifecycle_state": tx.lifecycle_state,
                "order_id": str(order.id) if order else None,
                "deferred_callbacks": len(deferred_callbacks),
                "partial_failures": len(partial_failures),
            },
        )
        await session.flush()

        return OndcConfirmResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            idempotent_replay=False,
            order_id=order.id if order else None,
            order_number=order.order_number if order else None,
            order_status=order.status if order else None,
            payment_id=payment.id if payment else None,
            payment_status=payment.status if payment else None,
            payable_amount_inr=order.total_amount if order else payable_total,
            currency=tx.currency,
            fulfillment_groups=self._serialize_fulfillment_groups(order, tx),
            partial_seller_failures=partial_failures,
            deferred_callbacks=deferred_callbacks,
        )

    # -----------------------------------------------------------------------
    # 5. STATUS
    # -----------------------------------------------------------------------

    async def status(
        self,
        session: AsyncSession,
        req: OndcStatusRequest,
    ) -> OndcStatusResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)
        if tx.lifecycle_state not in {
            "CONFIRM_RECEIVED",
            "STATUS_CHECKED",
            "UPDATE_SENT",
            "CANCELLED",
            "PARTIALLY_FAILED",
        }:
            raise OndcStateError(
                f"Cannot check ONDC 'status' before confirmation "
                f"(current state: '{tx.lifecycle_state}')."
            )

        seller_orders = dict(tx.seller_orders_json or {})
        target_bpps = [
            bpp_id
            for bpp_id in seller_orders
            if not bpp_id.startswith("_") and (req.bpp_id is None or bpp_id == req.bpp_id)
        ]
        if not target_bpps:
            raise OndcStateError("No confirmed seller orders found on this ONDC transaction.")

        message_id = f"msg-{uuid.uuid4().hex[:16]}"
        for bpp_id in target_bpps:
            seller = self.simulator.get_seller(bpp_id)
            s_info = seller_orders.get(bpp_id, {})
            if seller is None:
                continue
            ctx = self._build_context(
                action="status",
                transaction_id=tx.transaction_id,
                message_id=message_id,
                domain=tx.domain,
                city=tx.city,
                bpp_id=seller.bpp_id,
                bpp_uri=seller.bpp_uri,
            )
            outbound = {
                "context": ctx.model_dump(exclude_none=True),
                "message": {"order_id": s_info.get("seller_order_ref")},
            }
            _, auth_header = self.sign_outbound_payload(outbound)
            await self._record_protocol_message(
                session,
                transaction_id=tx.transaction_id,
                message_id=message_id,
                direction="OUTBOUND",
                action="status",
                bpp_id=seller.bpp_id,
                ack_status="ACK",
                signature_verified=True,
                http_status=200,
                retry_count=0,
                idempotency_key=f"out:{tx.transaction_id}:status:{seller.bpp_id}:{message_id}",
                payload_metadata={
                    "seller_order_ref": s_info.get("seller_order_ref"),
                    "authorization": auth_header,
                },
            )
            pkt, retries = await self._execute_with_retry(
                lambda s=seller, c=ctx, si=s_info: self.simulator.simulate_status_for_seller(
                    seller=s,
                    bap_context=c,
                    seller_order_ref=str(si.get("seller_order_ref")),
                    current_fulfillment_code=str(si.get("fulfillment_code", "Pending")),
                    simulate_next_state=req.simulate_next_state,
                    faults=req.simulation,
                )
            )
            await self.handle_callback(
                session,
                action="on_status",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
                retry_count=retries,
            )

        order = await self._load_order_with_groups(session, tx.order_id)
        await session.flush()
        return OndcStatusResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            order_id=order.id if order else None,
            order_number=order.order_number if order else None,
            parent_order_status=order.status if order else None,
            seller_fulfillments=self._serialize_fulfillment_groups(order, tx),
        )

    # -----------------------------------------------------------------------
    # 6. CANCEL (Per-seller or Full Order Cancellation + Parent Aggregation)
    # -----------------------------------------------------------------------

    async def cancel(
        self,
        session: AsyncSession,
        req: OndcCancelRequest,
    ) -> OndcCancelResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)
        if not req.explicit_user_confirmation or req.confirmation_actor != "USER":
            raise GuardrailViolationError(
                "Explicit USER confirmation is required to cancel an ONDC seller order.",
                details={"transaction_id": tx.transaction_id},
            )

        if tx.lifecycle_state not in {
            "CONFIRM_RECEIVED",
            "STATUS_CHECKED",
            "UPDATE_SENT",
            "CANCELLED",
            "PARTIALLY_FAILED",
        }:
            raise OndcStateError(f"Cannot execute 'cancel' in state '{tx.lifecycle_state}'.")

        seller_orders = dict(tx.seller_orders_json or {})
        target_bpps = [
            bpp_id
            for bpp_id in seller_orders
            if not bpp_id.startswith("_") and (req.bpp_id is None or bpp_id == req.bpp_id)
        ]
        if not target_bpps:
            raise OndcNotFoundError("No matching confirmed ONDC seller found for cancellation.")

        message_id = f"msg-{uuid.uuid4().hex[:16]}"
        cancelled_bpps: list[str] = []

        for bpp_id in target_bpps:
            seller = self.simulator.get_seller(bpp_id)
            s_info = seller_orders.get(bpp_id, {})
            if seller is None:
                continue
            idem_key = f"out:{tx.transaction_id}:cancel:{seller.bpp_id}:{req.idempotency_key}"
            existing = (
                await session.execute(
                    select(OndcProtocolMessage).where(
                        OndcProtocolMessage.idempotency_key == idem_key
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                cancelled_bpps.append(bpp_id)
                continue

            ctx = self._build_context(
                action="cancel",
                transaction_id=tx.transaction_id,
                message_id=message_id,
                domain=tx.domain,
                city=tx.city,
                bpp_id=seller.bpp_id,
                bpp_uri=seller.bpp_uri,
            )
            outbound = {
                "context": ctx.model_dump(exclude_none=True),
                "message": {
                    "order_id": s_info.get("seller_order_ref"),
                    "cancellation_reason_id": req.cancellation_reason_id,
                },
            }
            _, auth_header = self.sign_outbound_payload(outbound)
            await self._record_protocol_message(
                session,
                transaction_id=tx.transaction_id,
                message_id=message_id,
                direction="OUTBOUND",
                action="cancel",
                bpp_id=seller.bpp_id,
                ack_status="ACK",
                signature_verified=True,
                http_status=200,
                retry_count=0,
                idempotency_key=idem_key,
                payload_metadata={
                    "reason_id": req.cancellation_reason_id,
                    "authorization": auth_header,
                },
            )
            pkt, retries = await self._execute_with_retry(
                lambda s=seller, c=ctx, si=s_info: self.simulator.simulate_cancel_for_seller(
                    seller=s,
                    bap_context=c,
                    seller_order_ref=str(si.get("seller_order_ref")),
                    cancellation_reason_id=req.cancellation_reason_id,
                    faults=req.simulation,
                )
            )
            ack = await self.handle_callback(
                session,
                action="on_cancel",
                raw_body=pkt.raw_body,
                authorization_header=pkt.authorization_header,
                retry_count=retries,
            )
            if ack.message.ack.status == "ACK":
                cancelled_bpps.append(bpp_id)

        order = await self._load_order_with_groups(session, tx.order_id)
        await self._record_audit(
            session,
            actor_type="USER",
            actor_id=str(req.user_id),
            action="ONDC_CANCEL_EXECUTED",
            resource_id=tx.transaction_id,
            after_state={
                "cancelled_bpps": cancelled_bpps,
                "parent_order_status": order.status if order else None,
                "lifecycle_state": tx.lifecycle_state,
            },
        )
        await session.flush()

        return OndcCancelResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            order_id=order.id if order else None,
            parent_order_status=order.status if order else None,
            cancelled_bpp_ids=cancelled_bpps,
            seller_fulfillments=self._serialize_fulfillment_groups(order, tx),
        )

    # -----------------------------------------------------------------------
    # 7. UPDATE
    # -----------------------------------------------------------------------

    async def update(
        self,
        session: AsyncSession,
        req: OndcUpdateRequest,
    ) -> OndcUpdateResponse:
        tx = await self._require_transaction(session, req.transaction_id, req.user_id)
        if tx.lifecycle_state not in {
            "CONFIRM_RECEIVED",
            "STATUS_CHECKED",
            "UPDATE_SENT",
            "PARTIALLY_FAILED",
        }:
            raise OndcStateError(f"Cannot execute 'update' in state '{tx.lifecycle_state}'.")

        seller_orders = dict(tx.seller_orders_json or {})
        s_info = seller_orders.get(req.bpp_id)
        seller = self.simulator.get_seller(req.bpp_id)
        if s_info is None or seller is None:
            raise OndcNotFoundError(f"Seller '{req.bpp_id}' not found on ONDC transaction.")

        message_id = f"msg-{uuid.uuid4().hex[:16]}"
        self._transition_state(tx, "UPDATE_SENT")
        ctx = self._build_context(
            action="update",
            transaction_id=tx.transaction_id,
            message_id=message_id,
            domain=tx.domain,
            city=tx.city,
            bpp_id=seller.bpp_id,
            bpp_uri=seller.bpp_uri,
        )
        outbound = {
            "context": ctx.model_dump(exclude_none=True),
            "message": {
                "update_target": req.update_target,
                "order": {
                    "id": s_info.get("seller_order_ref"),
                    "instructions": req.instructions,
                },
            },
        }
        _, auth_header = self.sign_outbound_payload(outbound)
        await self._record_protocol_message(
            session,
            transaction_id=tx.transaction_id,
            message_id=message_id,
            direction="OUTBOUND",
            action="update",
            bpp_id=seller.bpp_id,
            ack_status="ACK",
            signature_verified=True,
            http_status=200,
            retry_count=0,
            idempotency_key=f"out:{tx.transaction_id}:update:{seller.bpp_id}:{req.idempotency_key}",
            payload_metadata={
                "update_target": req.update_target,
                "authorization": auth_header,
            },
        )
        pkt, retries = await self._execute_with_retry(
            lambda: self.simulator.simulate_update_for_seller(
                seller=seller,
                bap_context=ctx,
                seller_order_ref=str(s_info.get("seller_order_ref")),
                update_target=req.update_target,
                instructions=req.instructions,
                faults=req.simulation,
            )
        )
        ack = await self.handle_callback(
            session,
            action="on_update",
            raw_body=pkt.raw_body,
            authorization_header=pkt.authorization_header,
            retry_count=retries,
        )
        await session.flush()
        return OndcUpdateResponse(
            transaction_id=tx.transaction_id,
            message_id=message_id,
            lifecycle_state=tx.lifecycle_state,
            simulated=tx.simulated,
            bpp_id=seller.bpp_id,
            update_target=req.update_target,
            ack_status=ack.message.ack.status,
            seller_response=pkt.payload.get("message", {}),
        )

    # -----------------------------------------------------------------------
    # ASYNC CALLBACK INGESTION (on_search .. on_update)
    # -----------------------------------------------------------------------

    async def handle_callback(
        self,
        session: AsyncSession,
        *,
        action: BecknCallbackAction,
        raw_body: bytes,
        authorization_header: str | None,
        retry_count: int = 0,
    ) -> BecknAckResponse:
        # 1. Strict schema validation
        try:
            parsed_json = json.loads(raw_body.decode("utf-8"))
            envelope = BecknCallbackEnvelope.model_validate(parsed_json)
        except Exception as exc:
            await self._record_dead_letter(
                session,
                transaction_id="unknown",
                message_id=None,
                action=action,
                bpp_id=None,
                reason_code="SCHEMA_VALIDATION_FAILED",
                error_detail=str(exc),
            )
            await session.flush()
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="JSON-SCHEMA-ERROR",
                    code="SCHEMA_VALIDATION_FAILED",
                    message=f"Invalid Beckn callback payload: {exc}",
                ),
            )

        ctx = envelope.context
        if ctx.action != action:
            await self._record_dead_letter(
                session,
                transaction_id=ctx.transaction_id,
                message_id=ctx.message_id,
                action=action,
                bpp_id=ctx.bpp_id,
                reason_code="ACTION_MISMATCH",
                error_detail=(
                    f"Endpoint action '{action}' does not match context.action '{ctx.action}'."
                ),
            )
            await session.flush()
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="CONTEXT-ERROR",
                    code="ACTION_MISMATCH",
                    message="Callback context.action does not match endpoint action.",
                ),
            )

        # 2. Callback timestamp skew check
        try:
            cb_ts = datetime.fromisoformat(ctx.timestamp.replace("Z", "+00:00"))
            if cb_ts.tzinfo is None:
                cb_ts = cb_ts.replace(tzinfo=UTC)
            skew = abs((datetime.now(UTC) - cb_ts).total_seconds())
            if skew > self._settings.ondc_callback_max_skew_seconds:
                await self._record_dead_letter(
                    session,
                    transaction_id=ctx.transaction_id,
                    message_id=ctx.message_id,
                    action=action,
                    bpp_id=ctx.bpp_id,
                    reason_code="TIMESTAMP_SKEW_EXCEEDED",
                    error_detail=(
                        f"Callback timestamp skew {skew:.1f}s exceeded max "
                        f"{self._settings.ondc_callback_max_skew_seconds}s."
                    ),
                )
                await session.flush()
                return BecknAckResponse(
                    message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                    error=BecknError(
                        type="CONTEXT-ERROR",
                        code="TIMESTAMP_SKEW_EXCEEDED",
                        message="Callback timestamp is outside allowed replay window.",
                    ),
                )
        except ValueError as exc:
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="CONTEXT-ERROR",
                    code="INVALID_TIMESTAMP",
                    message=f"Invalid ISO-8601 callback timestamp: {exc}",
                ),
            )

        # 3. Cryptographic Ed25519 + BLAKE-512 signature verification
        pub_key_b64: str | None = None
        if authorization_header:
            try:
                parsed_auth = parse_beckn_authorization_header(authorization_header)
                pub_key_b64 = self.simulator.lookup_public_key(
                    parsed_auth.subscriber_id, parsed_auth.unique_key_id
                )
            except ValueError:
                pub_key_b64 = None

        ver = verify_beckn_authorization_header(
            header_value=authorization_header,
            raw_body=raw_body,
            public_key_b64=pub_key_b64,
            max_skew_seconds=self._settings.ondc_callback_max_skew_seconds,
        )
        if not ver.valid:
            await self._record_dead_letter(
                session,
                transaction_id=ctx.transaction_id,
                message_id=ctx.message_id,
                action=action,
                bpp_id=ctx.bpp_id,
                reason_code=ver.reason_code or "INVALID_SIGNATURE",
                error_detail=ver.error_message or "Callback signature verification failed.",
            )
            await self._record_audit(
                session,
                actor_type="SYSTEM",
                actor_id=ctx.bpp_id,
                action="ONDC_CALLBACK_SIGNATURE_REJECTED",
                resource_id=ctx.transaction_id,
                metadata={"action": action, "reason_code": ver.reason_code},
            )
            await session.flush()
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="CORE-ERROR",
                    code=ver.reason_code or "INVALID_SIGNATURE",
                    message=ver.error_message or "Invalid callback signature.",
                ),
            )

        # 4. Transaction lookup
        tx = (
            await session.execute(
                select(OndcTransaction).where(OndcTransaction.transaction_id == ctx.transaction_id)
            )
        ).scalar_one_or_none()
        if tx is None:
            await self._record_dead_letter(
                session,
                transaction_id=ctx.transaction_id,
                message_id=ctx.message_id,
                action=action,
                bpp_id=ctx.bpp_id,
                reason_code="UNKNOWN_TRANSACTION",
                error_detail=f"Unknown transaction_id '{ctx.transaction_id}'.",
            )
            await session.flush()
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="CONTEXT-ERROR",
                    code="UNKNOWN_TRANSACTION",
                    message="Unknown ONDC transaction_id.",
                ),
            )

        # 5. Replay protection / Idempotent duplicate callback handling
        cb_idem_key = f"cb:{ctx.transaction_id}:{action}:{ctx.bpp_id or 'unknown'}:{ctx.message_id}"
        existing_cb = (
            await session.execute(
                select(OndcProtocolMessage).where(
                    OndcProtocolMessage.idempotency_key == cb_idem_key
                )
            )
        ).scalar_one_or_none()
        if existing_cb is not None:
            # Safe idempotent ACK — zero duplicate orders or duplicate state mutations!
            await self._record_audit(
                session,
                actor_type="SYSTEM",
                actor_id=ctx.bpp_id,
                action="ONDC_CALLBACK_REPLAY_IGNORED",
                resource_id=tx.transaction_id,
                metadata={"action": action, "message_id": ctx.message_id},
            )
            await session.flush()
            return BecknAckResponse(message=BecknAckMessage(ack=BecknAckStatus(status="ACK")))

        # 6. Out-of-order callback protection
        required_states = CALLBACK_REQUIRED_STATES.get(action, set())
        if tx.lifecycle_state not in required_states:
            detail = (
                f"Out-of-order callback '{action}' received while transaction "
                f"is in state '{tx.lifecycle_state}'."
            )
            await self._record_dead_letter(
                session,
                transaction_id=tx.transaction_id,
                message_id=ctx.message_id,
                action=action,
                bpp_id=ctx.bpp_id,
                reason_code="OUT_OF_ORDER_CALLBACK",
                error_detail=detail,
            )
            await self._record_protocol_message(
                session,
                transaction_id=tx.transaction_id,
                message_id=ctx.message_id,
                direction="INBOUND_CALLBACK",
                action=action,
                bpp_id=ctx.bpp_id,
                ack_status="NACK",
                signature_verified=True,
                http_status=409,
                retry_count=retry_count,
                idempotency_key=f"ooo:{cb_idem_key}:{uuid.uuid4().hex[:6]}",
                payload_metadata={"state": tx.lifecycle_state},
                error_code="OUT_OF_ORDER_CALLBACK",
                error_message=detail,
            )
            await session.flush()
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=BecknError(
                    type="CONTEXT-ERROR",
                    code="OUT_OF_ORDER_CALLBACK",
                    message=detail,
                ),
            )

        # 7. Dispatch callback handler
        err_code = envelope.error.code if envelope.error else None
        err_msg = envelope.error.message if envelope.error else None

        if action == "on_search":
            await self._apply_on_search(tx, envelope)
        elif action == "on_select":
            await self._apply_on_select(session, tx, envelope)
        elif action == "on_init":
            await self._apply_on_init(tx, envelope)
        elif action == "on_confirm":
            await self._apply_on_confirm(session, tx, envelope)
        elif action == "on_status":
            await self._apply_on_status(session, tx, envelope)
        elif action == "on_cancel":
            await self._apply_on_cancel(session, tx, envelope)
        elif action == "on_update":
            await self._apply_on_update(tx, envelope)

        ack_val = "NACK" if envelope.error and action in {"on_init", "on_confirm"} else "ACK"
        await self._record_protocol_message(
            session,
            transaction_id=tx.transaction_id,
            message_id=ctx.message_id,
            direction="INBOUND_CALLBACK",
            action=action,
            bpp_id=ctx.bpp_id,
            ack_status=ack_val,
            signature_verified=True,
            http_status=200 if ack_val == "ACK" else 422,
            retry_count=retry_count,
            idempotency_key=cb_idem_key,
            payload_metadata={
                "bpp_id": ctx.bpp_id,
                "action": action,
                "has_error": envelope.error is not None,
                "message_keys": sorted(envelope.message.keys()),
            },
            error_code=err_code,
            error_message=err_msg,
        )
        await session.flush()
        if ack_val == "NACK" and envelope.error is not None:
            return BecknAckResponse(
                message=BecknAckMessage(ack=BecknAckStatus(status="NACK")),
                error=envelope.error,
            )
        return BecknAckResponse(message=BecknAckMessage(ack=BecknAckStatus(status="ACK")))

    # -----------------------------------------------------------------------
    # Callback State Reducers
    # -----------------------------------------------------------------------

    async def _apply_on_search(self, tx: OndcTransaction, envelope: BecknCallbackEnvelope) -> None:
        ctx = envelope.context
        catalog = envelope.message.get("catalog") or {}
        providers = catalog.get("bpp/providers") or []
        offers = list(tx.offers_json or [])

        for provider in providers:
            prov_id = str(provider.get("id") or "unknown")
            prov_name = str((provider.get("descriptor") or {}).get("name") or prov_id)
            for item in provider.get("items") or []:
                tags_map: dict[str, str] = {}
                for tag in item.get("tags") or []:
                    if tag.get("code") == "platform_ref":
                        for entry in tag.get("list") or []:
                            tags_map[str(entry.get("code"))] = str(entry.get("value", ""))

                price_obj = item.get("price") or {}
                price_inr = quantize_inr(Decimal(str(price_obj.get("value", "0.00"))))
                mrp_raw = price_obj.get("maximum_value")
                mrp_inr = quantize_inr(Decimal(str(mrp_raw))) if mrp_raw else None
                avail_count = int(
                    ((item.get("quantity") or {}).get("available") or {}).get("count", "0")
                )
                ret_win_raw = str(item.get("@ondc/org/return_window", "P7D"))
                ret_days = int("".join(ch for ch in ret_win_raw if ch.isdigit()) or "7")

                norm = OndcNormalizedOffer(
                    bpp_id=ctx.bpp_id or "unknown",
                    bpp_uri=ctx.bpp_uri or "",
                    provider_id=prov_id,
                    provider_name=prov_name,
                    merchant_id=uuid.UUID(tags_map["merchant_id"])
                    if tags_map.get("merchant_id")
                    else None,
                    merchant_code=tags_map.get("merchant_code") or None,
                    product_id=uuid.UUID(tags_map["product_id"])
                    if tags_map.get("product_id")
                    else None,
                    product_variant_id=uuid.UUID(tags_map["product_variant_id"])
                    if tags_map.get("product_variant_id")
                    else None,
                    item_id=str(item.get("id")),
                    title=str((item.get("descriptor") or {}).get("name") or item.get("id")),
                    brand=tags_map.get("brand") or None,
                    category=str(item.get("category_id") or "General"),
                    sku=str((item.get("descriptor") or {}).get("code") or ""),
                    price_inr=price_inr,
                    mrp_inr=mrp_inr,
                    currency=str(price_obj.get("currency") or "INR"),
                    gst_rate_pct=Decimal(tags_map.get("gst_rate_pct", "18.00")),
                    shipping_charge_inr=Decimal(tags_map.get("shipping_charge_inr", "0.00")),
                    in_stock=avail_count > 0,
                    available_quantity=avail_count,
                    fulfillment_id=str(item.get("fulfillment_id") or "F-STD"),
                    estimated_delivery_label=tags_map.get(
                        "estimated_delivery",
                        "Estimated 2–4 business days (not guaranteed)",
                    ),
                    return_window_days=ret_days,
                    returnable=bool(item.get("@ondc/org/returnable", True)),
                    cancellable=bool(item.get("@ondc/org/cancellable", True)),
                    is_inventory_reserved=False,
                    network_label="ONDC Simulator (Local)"
                    if tx.simulated
                    else f"ONDC {tx.environment.title()}",
                    simulated=tx.simulated,
                )
                offers.append(norm.model_dump(mode="json"))

        tx.offers_json = offers
        if tx.lifecycle_state == "SEARCH_SENT":
            tx.lifecycle_state = "SEARCH_RECEIVED"

    async def _apply_on_select(
        self,
        session: AsyncSession,
        tx: OndcTransaction,
        envelope: BecknCallbackEnvelope,
    ) -> None:
        ctx = envelope.context
        bpp_id = ctx.bpp_id or "unknown"
        quote_state = dict(
            tx.selected_quote_json or {"sellers": {}, "warnings": [], "has_blocking_issues": False}
        )
        sellers_map = dict(quote_state.get("sellers") or {})
        warnings = list(quote_state.get("warnings") or [])
        has_blocking = bool(quote_state.get("has_blocking_issues", False))

        # Index earlier search offers by (bpp_id, item_id) to detect price drift
        search_offer_map: dict[tuple[str, str], dict[str, Any]] = {
            (str(o.get("bpp_id")), str(o.get("item_id"))): o for o in (tx.offers_json or [])
        }

        order_msg = envelope.message.get("order") or {}
        if envelope.error and not order_msg:
            sellers_map[bpp_id] = OndcSellerQuoteRead(
                bpp_id=bpp_id,
                bpp_uri=ctx.bpp_uri or "",
                provider_id="unknown",
                provider_name=bpp_id,
                quote_ref=f"ERR-{uuid.uuid4().hex[:6].upper()}",
                subtotal_inr=Decimal("0.00"),
                gst_amount_inr=Decimal("0.00"),
                shipping_charge_inr=Decimal("0.00"),
                total_inr=Decimal("0.00"),
                stock_available=False,
                estimated_delivery_label="Unavailable",
                status="FAILED",
                error_message=envelope.error.message,
            ).model_dump(mode="json")
            quote_state["sellers"] = sellers_map
            tx.selected_quote_json = quote_state
            return

        provider_id = str((order_msg.get("provider") or {}).get("id") or "unknown")
        quote_obj = order_msg.get("quote") or {}
        quote_ref = str(quote_obj.get("id") or f"QT-{uuid.uuid4().hex[:8].upper()}")
        breakup = quote_obj.get("breakup") or []

        subtotal = Decimal("0.00")
        gst_total = Decimal("0.00")
        shipping_total = Decimal("0.00")
        price_changed = False
        price_change_notes: list[str] = []
        stock_ok = envelope.error is None
        parsed_items: list[dict[str, Any]] = []

        merchant_id_str: str | None = None
        provider_name = bpp_id
        eta_label = "Estimated 2–4 business days (not guaranteed)"

        for entry in breakup:
            title_type = str(entry.get("@ondc/org/title_type") or "")
            val = quantize_inr(Decimal(str((entry.get("price") or {}).get("value", "0.00"))))
            if title_type == "item":
                item_id = str(entry.get("@ondc/org/item_id"))
                qty = int((entry.get("@ondc/org/item_quantity") or {}).get("count", 1))
                unit_val = quantize_inr(
                    Decimal(
                        str(((entry.get("item") or {}).get("price") or {}).get("value", "0.00"))
                    )
                )
                avail = int(
                    (((entry.get("item") or {}).get("quantity") or {}).get("available") or {}).get(
                        "count", "0"
                    )
                )
                if avail < qty:
                    stock_ok = False
                    has_blocking = True
                    warnings.append(
                        f"Seller {bpp_id} item {item_id} has insufficient stock "
                        f"({avail} available, {qty} requested)."
                    )
                search_offer = search_offer_map.get((bpp_id, item_id))
                if search_offer:
                    merchant_id_str = search_offer.get("merchant_id")
                    provider_name = str(search_offer.get("provider_name") or provider_name)
                    eta_label = str(search_offer.get("estimated_delivery_label") or eta_label)
                    old_price = quantize_inr(Decimal(str(search_offer.get("price_inr", "0.00"))))
                    if old_price != unit_val:
                        price_changed = True
                        note = (
                            f"Price changed for '{search_offer.get('title')}' on {bpp_id}: "
                            f"search ₹{old_price} → live quote ₹{unit_val}."
                        )
                        price_change_notes.append(note)
                        warnings.append(note)
                subtotal += val
                parsed_items.append(
                    {
                        "item_id": item_id,
                        "product_id": search_offer.get("product_id") if search_offer else None,
                        "product_variant_id": search_offer.get("product_variant_id")
                        if search_offer
                        else item_id,
                        "title": str(entry.get("title") or item_id),
                        "sku": search_offer.get("sku") if search_offer else item_id,
                        "quantity": qty,
                        "unit_price_inr": str(unit_val),
                        "gst_rate_pct": str(search_offer.get("gst_rate_pct", "18.00"))
                        if search_offer
                        else "18.00",
                        "taxable_amount_inr": str(val),
                    }
                )
            elif title_type == "tax":
                gst_total += val
            elif title_type == "delivery":
                shipping_total += val

        grand_total = quantize_inr(subtotal + gst_total + shipping_total)
        # Revalidate merchant shipping/tax presence against DB when merchant is mapped
        if merchant_id_str:
            merchant = await session.get(Merchant, uuid.UUID(merchant_id_str))
            if merchant:
                m_setting = (
                    await session.execute(
                        select(MerchantSetting).where(MerchantSetting.merchant_id == merchant.id)
                    )
                ).scalar_one_or_none()
                ship_check = calculate_merchant_shipping(
                    merchant=merchant,
                    merchant_setting=m_setting,
                    merchant_subtotal_inr=subtotal + gst_total,
                )
                if ship_check.error_code:
                    has_blocking = True
                    warnings.append(ship_check.error_message or ship_check.error_code)

        seller_quote = OndcSellerQuoteRead(
            bpp_id=bpp_id,
            bpp_uri=ctx.bpp_uri or "",
            provider_id=provider_id,
            provider_name=provider_name,
            merchant_id=uuid.UUID(merchant_id_str) if merchant_id_str else None,
            quote_ref=quote_ref,
            subtotal_inr=quantize_inr(subtotal),
            gst_amount_inr=quantize_inr(gst_total),
            shipping_charge_inr=quantize_inr(shipping_total),
            total_inr=grand_total,
            currency="INR",
            price_changed=price_changed,
            price_change_detail="; ".join(price_change_notes) if price_change_notes else None,
            stock_available=stock_ok,
            estimated_delivery_label=eta_label,
            status="QUOTED" if stock_ok else "FAILED",
            error_message=envelope.error.message if envelope.error else None,
            items=parsed_items,
        )
        sellers_map[bpp_id] = seller_quote.model_dump(mode="json")
        quote_state["sellers"] = sellers_map
        quote_state["warnings"] = warnings
        quote_state["has_blocking_issues"] = has_blocking
        tx.selected_quote_json = quote_state

    async def _apply_on_init(self, tx: OndcTransaction, envelope: BecknCallbackEnvelope) -> None:
        if envelope.error is not None:
            tx.last_error = envelope.error.message
            return
        if tx.lifecycle_state == "INIT_SENT":
            tx.lifecycle_state = "INIT_RECEIVED"

    async def _apply_on_confirm(
        self,
        session: AsyncSession,
        tx: OndcTransaction,
        envelope: BecknCallbackEnvelope,
    ) -> None:
        ctx = envelope.context
        bpp_id = ctx.bpp_id or "unknown"
        if envelope.error is not None:
            tx.last_error = envelope.error.message
            return

        order_payload = envelope.message.get("order") or {}
        seller_order_ref = str(order_payload.get("id") or f"ONDC-{uuid.uuid4().hex[:8].upper()}")

        quote_state = dict(tx.selected_quote_json or {})
        sellers_map = dict(quote_state.get("sellers") or {})
        init_summary = dict(quote_state.get("init_summary") or {})
        q_dict = sellers_map.get(bpp_id)
        if not q_dict:
            return

        seller_orders_map = dict(tx.seller_orders_json or {})
        confirm_ctx = dict(seller_orders_map.get("_confirm_context") or {})
        payment_ref = str(confirm_ctx.get("payment_ref") or f"SIM-ONDC-{uuid.uuid4().hex[:10]}")
        confirm_idem = str(confirm_ctx.get("idempotency_key") or tx.transaction_id)
        payment_method = str(confirm_ctx.get("payment_method") or "UPI")

        # 1. Idempotently create or fetch single parent Order (unique idempotency_key)
        parent_order: Order | None = None
        if tx.order_id is not None:
            parent_order = await self._load_order_with_groups(session, tx.order_id)
        if parent_order is None:
            existing_by_idem = (
                await session.execute(
                    select(Order)
                    .options(
                        selectinload(Order.fulfillment_groups),
                        selectinload(Order.shipments),
                        selectinload(Order.items),
                    )
                    .where(Order.idempotency_key == f"ondc-order:{tx.transaction_id}")
                )
            ).scalar_one_or_none()
            parent_order = existing_by_idem

        if parent_order is None:
            parent_order = Order(
                order_number=f"ORD-ONDC-{uuid.uuid4().hex[:8].upper()}",
                user_id=tx.user_id,
                shipping_address_snapshot=init_summary.get("address_snapshot") or {"city": tx.city},
                status="CONFIRMED",
                currency="INR",
                subtotal_amount=Decimal("0.00"),
                discount_amount=Decimal("0.00"),
                gst_amount=Decimal("0.00"),
                delivery_charge=Decimal("0.00"),
                total_amount=Decimal("0.00"),
                idempotency_key=f"ondc-order:{tx.transaction_id}",
                notes=(
                    f"ONDC Beckn {tx.protocol_version} order (tx={tx.transaction_id}, "
                    f"env={tx.environment}, simulated={tx.simulated})"
                ),
            )
            session.add(parent_order)
            await session.flush()
            tx.order_id = parent_order.id

            session.add(
                OrderStatusHistory(
                    order_id=parent_order.id,
                    from_status="CREATED",
                    to_status="CONFIRMED",
                    changed_by_type="SYSTEM",
                    changed_by_id="ondc_beckn_connector",
                    reason="ONDC on_confirm callback verified via Ed25519 + BLAKE-512.",
                    metadata_json={
                        "transaction_id": tx.transaction_id,
                        "simulated": tx.simulated,
                    },
                )
            )

            # Create single sandbox Payment linked to parent order (idempotent!)
            pay_idem = f"ondc-pay:{tx.transaction_id}:{confirm_idem}"
            existing_pay = (
                await session.execute(select(Payment).where(Payment.idempotency_key == pay_idem))
            ).scalar_one_or_none()
            if existing_pay is None:
                pay_amount = quantize_inr(
                    Decimal(str(init_summary.get("grand_total_inr", q_dict["total_inr"])))
                )
                payment = Payment(
                    order_id=parent_order.id,
                    user_id=tx.user_id,
                    provider="DEMO",
                    payment_method=payment_method,
                    provider_payment_id=payment_ref,
                    transaction_reference=payment_ref,
                    idempotency_key=pay_idem,
                    status="CAPTURED",
                    amount=pay_amount,
                    currency="INR",
                    captured_at=datetime.now(UTC),
                    metadata_json={
                        "simulated": True,
                        "ondc_transaction_id": tx.transaction_id,
                    },
                )
                session.add(payment)
                await session.flush()
                session.add(
                    PaymentTransaction(
                        payment_id=payment.id,
                        transaction_type="CAPTURE",
                        transaction_reference=f"TXN-{payment_ref}",
                        provider_transaction_id=payment_ref,
                        idempotency_key=f"txn-{pay_idem}",
                        status="SUCCESS",
                        amount=pay_amount,
                        currency="INR",
                        redacted_response_json={
                            "simulated": True,
                            "ondc_tx": tx.transaction_id,
                        },
                    )
                )

        # 2. Prevent duplicate fulfillment group if this seller already confirmed
        if bpp_id in seller_orders_map and not bpp_id.startswith("_"):
            return

        merchant_id = uuid.UUID(str(q_dict["merchant_id"]))
        seller_subtotal = quantize_inr(Decimal(str(q_dict["subtotal_inr"])))
        seller_gst = quantize_inr(Decimal(str(q_dict["gst_amount_inr"])))
        seller_ship = quantize_inr(Decimal(str(q_dict["shipping_charge_inr"])))
        seller_total = quantize_inr(Decimal(str(q_dict["total_inr"])))

        shipment = Shipment(
            order_id=parent_order.id,
            merchant_id=merchant_id,
            carrier_name="ONDC Logistics Simulator" if tx.simulated else "ONDC Logistics",
            tracking_number=f"ONDC-TRK-{uuid.uuid4().hex[:10].upper()}",
            status="PENDING",
            estimated_delivery_at=datetime.now(UTC) + timedelta(days=3),
        )
        session.add(shipment)
        await session.flush()

        fg = MerchantFulfillmentGroup(
            fulfillment_number=f"FG-{seller_order_ref}",
            order_id=parent_order.id,
            merchant_id=merchant_id,
            shipment_id=shipment.id,
            status="CONFIRMED",
            currency="INR",
            subtotal_amount=seller_subtotal,
            discount_amount=Decimal("0.00"),
            gst_amount=seller_gst,
            shipping_amount=seller_ship,
            payable_amount=seller_total,
            estimated_delivery_label=str(
                q_dict.get("estimated_delivery_label")
                or "Estimated 2–4 business days (not guaranteed)"
            ),
            metadata_json={
                "network": "ONDC",
                "bpp_id": bpp_id,
                "provider_id": q_dict.get("provider_id"),
                "seller_order_ref": seller_order_ref,
                "quote_ref": q_dict.get("quote_ref"),
                "ondc_transaction_id": tx.transaction_id,
                "simulated": tx.simulated,
            },
        )
        session.add(fg)

        # Create OrderItems and decrement inventory deterministically
        for item in q_dict.get("items", []):
            var_uuid = uuid.UUID(str(item["product_variant_id"]))
            prod_uuid = uuid.UUID(str(item["product_id"]))
            qty = int(item["quantity"])
            unit_price = quantize_inr(Decimal(str(item["unit_price_inr"])))
            gst_rate = Decimal(str(item.get("gst_rate_pct", "18.00")))
            tax = calculate_item_gst(
                unit_price_inr=unit_price,
                quantity=qty,
                gst_rate_pct=gst_rate,
                gst_inclusive=True,
            )
            session.add(
                OrderItem(
                    order_id=parent_order.id,
                    merchant_id=merchant_id,
                    product_id=prod_uuid,
                    product_variant_id=var_uuid,
                    merchant_external_order_id=seller_order_ref,
                    product_name_snapshot=str(item["title"]),
                    sku_snapshot=str(item.get("sku") or str(var_uuid)[:12]),
                    quantity=qty,
                    unit_price=unit_price,
                    gst_rate_pct=tax.gst_rate_pct,
                    gst_amount=tax.gst_amount_inr,
                    discount_amount=Decimal("0.00"),
                    line_total=tax.line_total_inr,
                    currency="INR",
                    item_status="CONFIRMED",
                )
            )
            inv = (
                await session.execute(
                    select(Inventory)
                    .where(
                        Inventory.product_variant_id == var_uuid,
                        Inventory.merchant_id == merchant_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inv is not None and inv.available_quantity >= qty:
                inv.stock_quantity -= qty

        # Update parent order cumulative deterministic totals
        parent_order.subtotal_amount = quantize_inr(parent_order.subtotal_amount + seller_subtotal)
        parent_order.gst_amount = quantize_inr(parent_order.gst_amount + seller_gst)
        parent_order.delivery_charge = quantize_inr(parent_order.delivery_charge + seller_ship)
        parent_order.total_amount = quantize_inr(parent_order.total_amount + seller_total)

        seller_orders_map[bpp_id] = {
            "bpp_id": bpp_id,
            "provider_id": q_dict.get("provider_id"),
            "provider_name": q_dict.get("provider_name"),
            "merchant_id": str(merchant_id),
            "seller_order_ref": seller_order_ref,
            "fulfillment_group_id": str(fg.id),
            "shipment_id": str(shipment.id),
            "fulfillment_code": "Pending",
            "status": "CONFIRMED",
            "total_inr": str(seller_total),
        }
        tx.seller_orders_json = seller_orders_map
        tx.lifecycle_state = "CONFIRM_RECEIVED"
        await session.flush()

    async def _apply_on_status(
        self,
        session: AsyncSession,
        tx: OndcTransaction,
        envelope: BecknCallbackEnvelope,
    ) -> None:
        bpp_id = envelope.context.bpp_id or "unknown"
        order_msg = envelope.message.get("order") or {}
        fulfillments = order_msg.get("fulfillments") or []
        f_code = str(
            ((fulfillments[0].get("state") or {}).get("descriptor") or {}).get("code")
            if fulfillments
            else "Pending"
        )
        fg_status = ONDC_FULFILLMENT_TO_FG_STATUS.get(f_code, "CONFIRMED")
        ship_status = ONDC_FULFILLMENT_TO_SHIPMENT_STATUS.get(f_code, "PENDING")
        item_status = ONDC_FULFILLMENT_TO_ITEM_STATUS.get(f_code, "CONFIRMED")

        seller_orders = dict(tx.seller_orders_json or {})
        s_info = dict(seller_orders.get(bpp_id) or {})
        if s_info:
            s_info["fulfillment_code"] = f_code
            s_info["status"] = fg_status
            seller_orders[bpp_id] = s_info
            tx.seller_orders_json = seller_orders

        order = await self._load_order_with_groups(session, tx.order_id)
        if order and s_info.get("merchant_id"):
            m_uuid = uuid.UUID(str(s_info["merchant_id"]))
            prev_status = order.status
            for fg in order.fulfillment_groups:
                if fg.merchant_id == m_uuid and fg.status != "CANCELLED":
                    fg.status = fg_status
            for sh in order.shipments:
                if sh.merchant_id == m_uuid and sh.status != "FAILED":
                    sh.status = ship_status
            for it in order.items:
                if it.merchant_id == m_uuid and it.item_status != "CANCELLED":
                    it.item_status = item_status
            order.status = self._aggregate_parent_order_status(order)
            if order.status == "DELIVERED" and order.delivered_at is None:
                order.delivered_at = datetime.now(UTC)
            if order.status != prev_status:
                session.add(
                    OrderStatusHistory(
                        order_id=order.id,
                        from_status=prev_status,
                        to_status=order.status,
                        changed_by_type="MERCHANT",
                        changed_by_id=bpp_id,
                        reason=f"ONDC on_status update ({f_code}) from {bpp_id}.",
                    )
                )

        if tx.lifecycle_state != "CANCELLED":
            tx.lifecycle_state = "STATUS_CHECKED"

    async def _apply_on_cancel(
        self,
        session: AsyncSession,
        tx: OndcTransaction,
        envelope: BecknCallbackEnvelope,
    ) -> None:
        bpp_id = envelope.context.bpp_id or "unknown"
        seller_orders = dict(tx.seller_orders_json or {})
        s_info = dict(seller_orders.get(bpp_id) or {})
        if not s_info:
            return

        already_cancelled = s_info.get("status") == "CANCELLED"
        s_info["fulfillment_code"] = "Cancelled"
        s_info["status"] = "CANCELLED"
        seller_orders[bpp_id] = s_info
        tx.seller_orders_json = seller_orders

        order = await self._load_order_with_groups(session, tx.order_id)
        if order and s_info.get("merchant_id"):
            m_uuid = uuid.UUID(str(s_info["merchant_id"]))
            prev_status = order.status
            for fg in order.fulfillment_groups:
                if fg.merchant_id == m_uuid:
                    fg.status = "CANCELLED"
            for sh in order.shipments:
                if sh.merchant_id == m_uuid:
                    sh.status = "FAILED"
            for it in order.items:
                if it.merchant_id == m_uuid and it.item_status != "CANCELLED":
                    it.item_status = "CANCELLED"
                    # Release inventory safely on first cancellation
                    if not already_cancelled:
                        inv = (
                            await session.execute(
                                select(Inventory)
                                .where(
                                    Inventory.product_variant_id == it.product_variant_id,
                                    Inventory.merchant_id == m_uuid,
                                )
                                .with_for_update()
                            )
                        ).scalar_one_or_none()
                        if inv is not None:
                            inv.stock_quantity += it.quantity

            order.status = self._aggregate_parent_order_status(order)
            if order.status == "CANCELLED" and order.cancelled_at is None:
                order.cancelled_at = datetime.now(UTC)
            session.add(
                OrderStatusHistory(
                    order_id=order.id,
                    from_status=prev_status,
                    to_status=order.status,
                    changed_by_type="MERCHANT",
                    changed_by_id=bpp_id,
                    reason=f"ONDC seller fulfillment group cancelled ({bpp_id}).",
                )
            )

        # Transition transaction to CANCELLED only when all confirmed seller orders are cancelled
        active_sellers = [
            v
            for k, v in seller_orders.items()
            if not k.startswith("_") and isinstance(v, dict) and v.get("status") != "CANCELLED"
        ]
        if not active_sellers:
            tx.lifecycle_state = "CANCELLED"
        else:
            tx.lifecycle_state = "STATUS_CHECKED"

    async def _apply_on_update(self, tx: OndcTransaction, envelope: BecknCallbackEnvelope) -> None:
        bpp_id = envelope.context.bpp_id or "unknown"
        seller_orders = dict(tx.seller_orders_json or {})
        s_info = dict(seller_orders.get(bpp_id) or {})
        if s_info:
            order_msg = envelope.message.get("order") or {}
            s_info["last_update"] = {
                "target": order_msg.get("update_target"),
                "instructions": order_msg.get("updated_instructions"),
                "updated_at": self._iso_now(),
            }
            seller_orders[bpp_id] = s_info
            tx.seller_orders_json = seller_orders

    # -----------------------------------------------------------------------
    # Inspection, Queries & Network Health
    # -----------------------------------------------------------------------

    async def _load_order_with_groups(
        self, session: AsyncSession, order_id: uuid.UUID | None
    ) -> Order | None:
        if order_id is None:
            return None
        return (
            await session.execute(
                select(Order)
                .options(
                    selectinload(Order.fulfillment_groups),
                    selectinload(Order.shipments),
                    selectinload(Order.items),
                )
                .where(Order.id == order_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    def _serialize_fulfillment_groups(
        order: Order | None, tx: OndcTransaction
    ) -> list[dict[str, Any]]:
        if order is None:
            return []
        out: list[dict[str, Any]] = []
        for fg in order.fulfillment_groups:
            meta = dict(fg.metadata_json or {})
            out.append(
                {
                    "fulfillment_group_id": str(fg.id),
                    "fulfillment_number": fg.fulfillment_number,
                    "merchant_id": str(fg.merchant_id),
                    "bpp_id": meta.get("bpp_id"),
                    "provider_id": meta.get("provider_id"),
                    "seller_order_ref": meta.get("seller_order_ref"),
                    "status": fg.status,
                    "payable_amount_inr": str(fg.payable_amount),
                    "estimated_delivery_label": fg.estimated_delivery_label,
                    "simulated": tx.simulated,
                }
            )
        return out

    async def list_transactions(
        self, session: AsyncSession, *, user_id: uuid.UUID | None = None, limit: int = 25
    ) -> list[OndcTransactionSummaryRead]:
        stmt = select(OndcTransaction).order_by(OndcTransaction.created_at.desc()).limit(limit)
        if user_id is not None:
            stmt = stmt.where(OndcTransaction.user_id == user_id)
        rows = (await session.execute(stmt)).scalars().all()
        return [OndcTransactionSummaryRead.model_validate(r) for r in rows]

    async def get_transaction_detail(
        self,
        session: AsyncSession,
        *,
        transaction_id: str,
        user_id: uuid.UUID | None = None,
    ) -> OndcTransactionDetailResponse:
        tx = await self._require_transaction(session, transaction_id, user_id)
        msgs = (
            (
                await session.execute(
                    select(OndcProtocolMessage)
                    .where(OndcProtocolMessage.transaction_id == tx.transaction_id)
                    .order_by(OndcProtocolMessage.occurred_at.asc())
                )
            )
            .scalars()
            .all()
        )
        dlqs = (
            (
                await session.execute(
                    select(OndcDeadLetter)
                    .where(OndcDeadLetter.transaction_id == tx.transaction_id)
                    .order_by(OndcDeadLetter.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        return OndcTransactionDetailResponse(
            transaction=OndcTransactionSummaryRead.model_validate(tx),
            offers=list(tx.offers_json or []),
            selected_quote=dict(tx.selected_quote_json or {}),
            seller_orders={
                k: v for k, v in (tx.seller_orders_json or {}).items() if not k.startswith("_")
            },
            messages=[OndcProtocolMessageRead.model_validate(m) for m in msgs],
            dead_letters=[OndcDeadLetterRead.model_validate(d) for d in dlqs],
            simulation_disclosure=self.disclosure,
        )

    async def list_dead_letters(
        self, session: AsyncSession, *, transaction_id: str | None = None, limit: int = 50
    ) -> list[OndcDeadLetterRead]:
        stmt = select(OndcDeadLetter).order_by(OndcDeadLetter.created_at.desc()).limit(limit)
        if transaction_id:
            stmt = stmt.where(OndcDeadLetter.transaction_id == transaction_id)
        rows = (await session.execute(stmt)).scalars().all()
        return [OndcDeadLetterRead.model_validate(r) for r in rows]

    async def get_network_health(self, session: AsyncSession) -> OndcNetworkHealthResponse:
        tx_count = int((await session.execute(select(func.count(OndcTransaction.id)))).scalar_one())
        dlq_count = int((await session.execute(select(func.count(OndcDeadLetter.id)))).scalar_one())

        sandbox_configured = bool(
            self._settings.ondc_env in {"sandbox", "production"}
            and self._settings.ondc_gateway_url
            and self._bap_key_from_env
        )
        connectivity_status: str = "SIMULATOR_ONLY"
        live_connected = False
        detail = (
            "No live ONDC sandbox/production gateway credentials configured. "
            "Operating strictly in local deterministic Beckn v1.2.0 simulator mode."
        )

        if sandbox_configured:
            try:
                async with httpx.AsyncClient(timeout=3.0) as client:
                    resp = await client.get(self._settings.ondc_gateway_url)
                if resp.status_code < 500:
                    connectivity_status = "SANDBOX_REACHABLE"
                    live_connected = True
                    detail = f"ONDC gateway reachable (HTTP {resp.status_code})."
                else:
                    connectivity_status = "SANDBOX_UNREACHABLE"
                    detail = f"ONDC gateway returned HTTP {resp.status_code}."
            except Exception as exc:
                connectivity_status = "SANDBOX_UNREACHABLE"
                detail = f"ONDC sandbox gateway unreachable: {exc}"

        return OndcNetworkHealthResponse(
            environment=self._settings.ondc_env,
            protocol_version=self._settings.ondc_protocol_version,
            domain=self._settings.ondc_domain,
            bap_id=self._settings.ondc_bap_id,
            bap_uri=self._settings.ondc_bap_uri,
            bap_key_configured=True,
            sandbox_credentials_configured=sandbox_configured,
            live_network_connected=live_connected,
            connectivity_status=connectivity_status,  # type: ignore[arg-type]
            connectivity_detail=detail,
            simulated_sellers=[
                {
                    "bpp_id": s.bpp_id,
                    "provider_id": s.provider_id,
                    "display_name": s.display_name,
                    "merchant_code": s.merchant_code,
                    "unique_key_id": s.unique_key_id,
                    "simulated": True,
                }
                for s in self.simulator.sellers
            ],
            transaction_count=tx_count,
            dead_letter_count=dlq_count,
        )
