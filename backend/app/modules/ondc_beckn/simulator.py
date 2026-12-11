from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.catalog.models import (
    Inventory,
    Product,
    ProductCategory,
    ProductPrice,
    ProductVariant,
)
from app.domains.merchants.models import Merchant, MerchantSetting
from app.modules.guardrail_cart_ledger.pricing_shipping_gst import (
    calculate_item_gst,
    calculate_merchant_shipping,
    quantize_inr,
)
from app.modules.ondc_beckn.beckn_schemas import BecknContext, OndcSimulationFaults
from app.modules.ondc_beckn.signing import (
    create_beckn_authorization_header,
    derive_deterministic_keypair,
)


@dataclass(frozen=True)
class SimulatedOndcSeller:
    bpp_id: str
    bpp_uri: str
    provider_id: str
    display_name: str
    merchant_code: str
    unique_key_id: str
    private_key_b64: str
    public_key_b64: str
    city: str = "std:080"


class SimulatedSellerTimeoutError(TimeoutError):
    """Raised by the local simulator to exercise bounded retries and dead-letter handling."""

    def __init__(self, bpp_id: str, action: str) -> None:
        super().__init__(f"Simulated ONDC seller '{bpp_id}' timed out on action '{action}'.")
        self.bpp_id = bpp_id
        self.action = action


@dataclass
class SimulatedCallbackPacket:
    bpp_id: str
    action: str
    raw_body: bytes
    payload: dict[str, Any]
    authorization_header: str
    simulated: bool = True


class DeterministicBecknSimulator:
    """Deterministic local ONDC Beckn v1.2.0 network simulator backed by real PostgreSQL catalog.

    IMPORTANT DISCLOSURE:
    All sellers in this simulator are local synthetic ONDC participants mapped onto seeded
    platform merchants. Cryptographic signing uses real RFC 8032 Ed25519 + BLAKE2b-512 keys
    registered in an in-memory simulated registry. No requests leave localhost.
    """

    def __init__(self) -> None:
        self._sellers: dict[str, SimulatedOndcSeller] = {}
        self._registry_keys: dict[tuple[str, str], str] = {}
        self._init_sellers()

    def _init_sellers(self) -> None:
        specs = [
            (
                "bpp.bharat-electronics.ondc.sim",
                "http://127.0.0.1:8000/api/v1/ondc/sim/bharat-electronics",
                "P-BHARAT-01",
                "Bharat Electronics ONDC (Simulated Seller)",
                "bharat-electronics-ondc",
                "bpp-bharat-k1",
            ),
            (
                "bpp.desistyle-d2c.ondc.sim",
                "http://127.0.0.1:8000/api/v1/ondc/sim/desistyle-d2c",
                "P-DESISTYLE-01",
                "DesiStyle Direct ONDC (Simulated Seller)",
                "desistyle-d2c",
                "bpp-desistyle-k1",
            ),
            (
                "bpp.metromart-hub.ondc.sim",
                "http://127.0.0.1:8000/api/v1/ondc/sim/metromart-hub",
                "P-METROMART-01",
                "MetroMart Retail ONDC (Simulated Seller)",
                "metro-mart-shopify",
                "bpp-metromart-k1",
            ),
        ]
        for bpp_id, bpp_uri, prov_id, name, m_code, key_id in specs:
            sk_b64, pk_b64 = derive_deterministic_keypair(f"{bpp_id}:{key_id}")
            seller = SimulatedOndcSeller(
                bpp_id=bpp_id,
                bpp_uri=bpp_uri,
                provider_id=prov_id,
                display_name=name,
                merchant_code=m_code,
                unique_key_id=key_id,
                private_key_b64=sk_b64,
                public_key_b64=pk_b64,
            )
            self._sellers[bpp_id] = seller
            self._registry_keys[(bpp_id, key_id)] = pk_b64

    @property
    def sellers(self) -> list[SimulatedOndcSeller]:
        return list(self._sellers.values())

    def get_seller(self, bpp_id: str) -> SimulatedOndcSeller | None:
        return self._sellers.get(bpp_id)

    def register_public_key(
        self, subscriber_id: str, unique_key_id: str, public_key_b64: str
    ) -> None:
        self._registry_keys[(subscriber_id, unique_key_id)] = public_key_b64

    def lookup_public_key(self, subscriber_id: str, unique_key_id: str) -> str | None:
        return self._registry_keys.get((subscriber_id, unique_key_id))

    def _sign_packet(
        self,
        *,
        seller: SimulatedOndcSeller,
        action: str,
        payload: dict[str, Any],
        corrupt_signature: bool = False,
        ttl_seconds: int = 300,
    ) -> SimulatedCallbackPacket:
        raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        auth_header = create_beckn_authorization_header(
            raw_body=raw_body,
            subscriber_id=seller.bpp_id,
            unique_key_id=seller.unique_key_id,
            private_key_b64=seller.private_key_b64,
            ttl_seconds=ttl_seconds,
        )
        if corrupt_signature:
            # Flip the first character of the base64 signature (keeps valid 64-byte base64 length)
            marker = 'signature="'
            idx = auth_header.find(marker)
            if idx != -1:
                pos = idx + len(marker)
                flipped = "B" if auth_header[pos] == "A" else "A"
                auth_header = auth_header[:pos] + flipped + auth_header[pos + 1 :]
        return SimulatedCallbackPacket(
            bpp_id=seller.bpp_id,
            action=action,
            raw_body=raw_body,
            payload=payload,
            authorization_header=auth_header,
            simulated=True,
        )

    @staticmethod
    def _iso_now() -> str:
        return datetime.now(UTC).isoformat().replace("+00:00", "Z")

    async def _maybe_delay(self, faults: OndcSimulationFaults | None) -> None:
        if faults and faults.delay_ms > 0:
            await asyncio.sleep(min(faults.delay_ms, 2000) / 1000.0)

    async def simulate_search(
        self,
        session: AsyncSession,
        *,
        bap_context: BecknContext,
        query: str,
        max_price_inr: Decimal | None = None,
        category: str | None = None,
        faults: OndcSimulationFaults | None = None,
    ) -> tuple[list[SimulatedCallbackPacket], list[dict[str, Any]]]:
        """Broadcast a Beckn `search` to all 3 simulated sellers backed by PostgreSQL products."""
        await self._maybe_delay(faults)

        tokens = [t.strip() for t in query.split() if len(t.strip()) >= 2]
        packets: list[SimulatedCallbackPacket] = []
        failures: list[dict[str, Any]] = []

        for seller in self.sellers:
            if faults and seller.bpp_id in faults.timeout_bpp_ids:
                failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": "SELLER_TIMEOUT",
                        "message": f"Simulated seller '{seller.bpp_id}' timed out on search.",
                    }
                )
                continue
            if faults and seller.bpp_id in faults.fail_bpp_ids:
                failures.append(
                    {
                        "bpp_id": seller.bpp_id,
                        "reason_code": "SELLER_UNAVAILABLE",
                        "message": f"Simulated seller '{seller.bpp_id}' returned NACK on search.",
                    }
                )
                continue

            merchant = (
                await session.execute(select(Merchant).where(Merchant.code == seller.merchant_code))
            ).scalar_one_or_none()
            if merchant is None:
                continue
            merchant_setting = (
                await session.execute(
                    select(MerchantSetting).where(MerchantSetting.merchant_id == merchant.id)
                )
            ).scalar_one_or_none()

            stmt = (
                select(Product, ProductVariant, ProductPrice, Inventory, ProductCategory)
                .join(ProductVariant, ProductVariant.product_id == Product.id)
                .join(ProductPrice, ProductPrice.product_variant_id == ProductVariant.id)
                .join(
                    Inventory,
                    (Inventory.product_variant_id == ProductVariant.id)
                    & (Inventory.merchant_id == merchant.id),
                )
                .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
                .where(
                    ProductPrice.merchant_id == merchant.id,
                    ProductPrice.is_active.is_(True),
                    Product.is_active.is_(True),
                )
            )
            if max_price_inr is not None:
                stmt = stmt.where(ProductPrice.selling_price <= max_price_inr)
            if category:
                stmt = stmt.where(ProductCategory.name.ilike(f"%{category}%"))
            if tokens and query.strip() != "*":
                match_clauses = []
                for tok in tokens[:5]:
                    pattern = f"%{tok}%"
                    match_clauses.extend(
                        [
                            Product.name.ilike(pattern),
                            Product.brand.ilike(pattern),
                            Product.short_description.ilike(pattern),
                            ProductCategory.name.ilike(pattern),
                        ]
                    )
                stmt = stmt.where(or_(*match_clauses))

            rows = (
                await session.execute(stmt.order_by(ProductPrice.selling_price.asc()).limit(6))
            ).all()
            # Ensure multi-seller discovery returns at least top 2 active items from each seller
            # when a broad query like "all" or generic shopping query misses one seller's terms
            if not rows and query.strip().lower() in {
                "all",
                "best",
                "deals",
                "catalog",
                "products",
            }:
                fallback_stmt = (
                    select(Product, ProductVariant, ProductPrice, Inventory, ProductCategory)
                    .join(ProductVariant, ProductVariant.product_id == Product.id)
                    .join(ProductPrice, ProductPrice.product_variant_id == ProductVariant.id)
                    .join(
                        Inventory,
                        (Inventory.product_variant_id == ProductVariant.id)
                        & (Inventory.merchant_id == merchant.id),
                    )
                    .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
                    .where(
                        ProductPrice.merchant_id == merchant.id,
                        ProductPrice.is_active.is_(True),
                        Product.is_active.is_(True),
                    )
                    .order_by(ProductPrice.selling_price.asc())
                    .limit(2)
                )
                rows = (await session.execute(fallback_stmt)).all()

            items_beckn: list[dict[str, Any]] = []
            seen_variants: set[uuid.UUID] = set()
            for prod, var, price, inv, cat in rows:
                if var.id in seen_variants:
                    continue
                seen_variants.add(var.id)
                avail_qty = inv.available_quantity
                ship = calculate_merchant_shipping(
                    merchant=merchant,
                    merchant_setting=merchant_setting,
                    merchant_subtotal_inr=price.selling_price,
                )
                items_beckn.append(
                    {
                        "id": str(var.id),
                        "fulfillment_id": f"F-{seller.provider_id}-STD",
                        "descriptor": {
                            "name": f"{prod.name} ({var.variant_name})"
                            if var.variant_name
                            else prod.name,
                            "code": var.sku,
                            "short_desc": prod.short_description or prod.name,
                        },
                        "category_id": cat.name if cat else "General",
                        "price": {
                            "currency": "INR",
                            "value": str(quantize_inr(price.selling_price)),
                            "maximum_value": str(quantize_inr(price.mrp)),
                        },
                        "quantity": {
                            "available": {"count": str(avail_qty)},
                            "maximum": {"count": str(min(avail_qty, 10))},
                        },
                        "@ondc/org/returnable": True,
                        "@ondc/org/cancellable": True,
                        "@ondc/org/return_window": f"P{ship.return_window_days or 7}D",
                        "tags": [
                            {
                                "code": "platform_ref",
                                "list": [
                                    {"code": "merchant_id", "value": str(merchant.id)},
                                    {"code": "merchant_code", "value": merchant.code},
                                    {"code": "product_id", "value": str(prod.id)},
                                    {"code": "product_variant_id", "value": str(var.id)},
                                    {"code": "brand", "value": prod.brand or ""},
                                    {"code": "gst_rate_pct", "value": str(prod.gst_rate_pct)},
                                    {
                                        "code": "shipping_charge_inr",
                                        "value": str(ship.shipping_charge_inr),
                                    },
                                    {
                                        "code": "estimated_delivery",
                                        "value": ship.estimated_delivery_label,
                                    },
                                ],
                            }
                        ],
                    }
                )

            if not items_beckn:
                continue

            cb_payload = {
                "context": {
                    "domain": bap_context.domain,
                    "country": bap_context.country,
                    "city": bap_context.city,
                    "action": "on_search",
                    "core_version": bap_context.core_version,
                    "bap_id": bap_context.bap_id,
                    "bap_uri": bap_context.bap_uri,
                    "bpp_id": seller.bpp_id,
                    "bpp_uri": seller.bpp_uri,
                    "transaction_id": bap_context.transaction_id,
                    "message_id": bap_context.message_id,
                    "timestamp": self._iso_now(),
                    "ttl": "PT30S",
                },
                "message": {
                    "catalog": {
                        "bpp/descriptor": {"name": seller.display_name},
                        "bpp/providers": [
                            {
                                "id": seller.provider_id,
                                "descriptor": {"name": merchant.name},
                                "fulfillments": [
                                    {
                                        "id": f"F-{seller.provider_id}-STD",
                                        "type": "Delivery",
                                    }
                                ],
                                "items": items_beckn,
                            }
                        ],
                    }
                },
            }
            corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
            packets.append(
                self._sign_packet(
                    seller=seller,
                    action="on_search",
                    payload=cb_payload,
                    corrupt_signature=corrupt,
                )
            )

        return packets, failures

    async def simulate_select_for_seller(
        self,
        session: AsyncSession,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        requested_items: list[dict[str, Any]],
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        """Produce a signed `on_select` callback with live DB price/stock + optional fault drift."""
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "select")

        merchant = (
            await session.execute(select(Merchant).where(Merchant.code == seller.merchant_code))
        ).scalar_one_or_none()
        merchant_setting = (
            await session.execute(
                select(MerchantSetting).where(MerchantSetting.merchant_id == merchant.id)
            )
            if merchant
            else None
        )
        m_setting = merchant_setting.scalar_one_or_none() if merchant_setting else None

        if faults and seller.bpp_id in faults.fail_bpp_ids:
            cb_payload = {
                "context": {
                    "domain": bap_context.domain,
                    "country": bap_context.country,
                    "city": bap_context.city,
                    "action": "on_select",
                    "core_version": bap_context.core_version,
                    "bap_id": bap_context.bap_id,
                    "bap_uri": bap_context.bap_uri,
                    "bpp_id": seller.bpp_id,
                    "bpp_uri": seller.bpp_uri,
                    "transaction_id": bap_context.transaction_id,
                    "message_id": bap_context.message_id,
                    "timestamp": self._iso_now(),
                    "ttl": "PT30S",
                },
                "message": {},
                "error": {
                    "type": "DOMAIN-ERROR",
                    "code": "40002",
                    "message": (
                        f"Simulated seller '{seller.bpp_id}' rejected select (item unavailable)."
                    ),
                },
            }
            return self._sign_packet(seller=seller, action="on_select", payload=cb_payload)

        breakup: list[dict[str, Any]] = []
        order_items: list[dict[str, Any]] = []
        subtotal = Decimal("0.00")
        total_gst = Decimal("0.00")
        stock_ok = True

        for req_item in requested_items:
            variant_id = uuid.UUID(str(req_item["item_id"]))
            qty = int(req_item["quantity"])
            row = (
                await session.execute(
                    select(Product, ProductVariant, ProductPrice, Inventory)
                    .join(ProductVariant, ProductVariant.product_id == Product.id)
                    .join(ProductPrice, ProductPrice.product_variant_id == ProductVariant.id)
                    .join(
                        Inventory,
                        (Inventory.product_variant_id == ProductVariant.id)
                        & (Inventory.merchant_id == merchant.id),
                    )
                    .where(
                        ProductVariant.id == variant_id,
                        ProductPrice.merchant_id == merchant.id,
                    )
                )
            ).first()
            if row is None:
                stock_ok = False
                continue
            prod, var, price, inv = row
            live_unit_price = quantize_inr(price.selling_price)
            if faults and faults.price_drift_inr is not None:
                live_unit_price = quantize_inr(
                    max(live_unit_price + faults.price_drift_inr, Decimal("1.00"))
                )

            avail_qty = inv.available_quantity
            if faults and faults.stock_override is not None:
                avail_qty = int(faults.stock_override)
            if avail_qty < qty:
                stock_ok = False

            tax = calculate_item_gst(
                unit_price_inr=live_unit_price,
                quantity=qty,
                gst_rate_pct=prod.gst_rate_pct,
                gst_inclusive=price.gst_inclusive,
            )
            subtotal += tax.taxable_amount_inr
            total_gst += tax.gst_amount_inr

            order_items.append(
                {
                    "id": str(var.id),
                    "fulfillment_id": req_item["fulfillment_id"],
                    "quantity": {"count": qty, "available": avail_qty},
                }
            )
            breakup.append(
                {
                    "@ondc/org/item_id": str(var.id),
                    "@ondc/org/item_quantity": {"count": qty},
                    "title": f"{prod.name} ({var.variant_name})" if var.variant_name else prod.name,
                    "@ondc/org/title_type": "item",
                    "item": {
                        "price": {"currency": "INR", "value": str(live_unit_price)},
                        "quantity": {"available": {"count": str(avail_qty)}},
                    },
                    "price": {"currency": "INR", "value": str(tax.taxable_amount_inr)},
                }
            )
            breakup.append(
                {
                    "@ondc/org/item_id": str(var.id),
                    "title": f"GST ({tax.gst_rate_pct}%)",
                    "@ondc/org/title_type": "tax",
                    "price": {"currency": "INR", "value": str(tax.gst_amount_inr)},
                }
            )

        shipping_res = calculate_merchant_shipping(
            merchant=merchant,
            merchant_setting=m_setting,
            merchant_subtotal_inr=subtotal + total_gst,
        )
        shipping_charge = shipping_res.shipping_charge_inr
        breakup.append(
            {
                "@ondc/org/item_id": f"F-{seller.provider_id}-STD",
                "title": "Delivery charges",
                "@ondc/org/title_type": "delivery",
                "price": {"currency": "INR", "value": str(shipping_charge)},
            }
        )
        grand_total = quantize_inr(subtotal + total_gst + shipping_charge)
        quote_ref = f"QT-{seller.provider_id}-{uuid.uuid4().hex[:8].upper()}"

        cb_payload: dict[str, Any] = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_select",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "provider": {"id": seller.provider_id},
                    "items": order_items,
                    "fulfillments": [
                        {
                            "id": f"F-{seller.provider_id}-STD",
                            "type": "Delivery",
                            "@ondc/org/TAT": "P3D",
                            "state": {
                                "descriptor": {
                                    "code": "Serviceable" if stock_ok else "Non-serviceable"
                                }
                            },
                        }
                    ],
                    "quote": {
                        "id": quote_ref,
                        "price": {"currency": "INR", "value": str(grand_total)},
                        "breakup": breakup,
                        "ttl": "PT15M",
                    },
                }
            },
        }
        if not stock_ok:
            cb_payload["error"] = {
                "type": "DOMAIN-ERROR",
                "code": "40002",
                "message": "Item quantity requested exceeds current seller inventory.",
            }

        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller,
            action="on_select",
            payload=cb_payload,
            corrupt_signature=corrupt,
        )

    async def simulate_init_for_seller(
        self,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        quote_dict: dict[str, Any],
        payment_method: str,
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "init")
        if faults and seller.bpp_id in faults.fail_bpp_ids:
            cb_payload = {
                "context": {
                    "domain": bap_context.domain,
                    "country": bap_context.country,
                    "city": bap_context.city,
                    "action": "on_init",
                    "core_version": bap_context.core_version,
                    "bap_id": bap_context.bap_id,
                    "bap_uri": bap_context.bap_uri,
                    "bpp_id": seller.bpp_id,
                    "bpp_uri": seller.bpp_uri,
                    "transaction_id": bap_context.transaction_id,
                    "message_id": bap_context.message_id,
                    "timestamp": self._iso_now(),
                    "ttl": "PT30S",
                },
                "message": {},
                "error": {
                    "type": "DOMAIN-ERROR",
                    "code": "30009",
                    "message": (
                        f"Simulated seller '{seller.bpp_id}' rejected init for pincode/terms."
                    ),
                },
            }
            return self._sign_packet(seller=seller, action="on_init", payload=cb_payload)

        cb_payload = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_init",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "provider": {"id": seller.provider_id},
                    "items": quote_dict.get("items", []),
                    "quote": {
                        "id": quote_dict.get("quote_ref"),
                        "price": {
                            "currency": "INR",
                            "value": str(quote_dict.get("total_inr", "0.00")),
                        },
                    },
                    "payment": {
                        "type": "ON-ORDER",
                        "collected_by": "BAP",
                        "status": "NOT-PAID",
                        "method": payment_method,
                        "@ondc/org/buyer_app_finder_fee_type": "percent",
                        "@ondc/org/buyer_app_finder_fee_amount": "3.0",
                    },
                }
            },
        }
        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller, action="on_init", payload=cb_payload, corrupt_signature=corrupt
        )

    async def simulate_confirm_for_seller(
        self,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        seller_order_ref: str,
        quote_dict: dict[str, Any],
        payment_ref: str,
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "confirm")
        if faults and seller.bpp_id in faults.fail_bpp_ids:
            cb_payload = {
                "context": {
                    "domain": bap_context.domain,
                    "country": bap_context.country,
                    "city": bap_context.city,
                    "action": "on_confirm",
                    "core_version": bap_context.core_version,
                    "bap_id": bap_context.bap_id,
                    "bap_uri": bap_context.bap_uri,
                    "bpp_id": seller.bpp_id,
                    "bpp_uri": seller.bpp_uri,
                    "transaction_id": bap_context.transaction_id,
                    "message_id": bap_context.message_id,
                    "timestamp": self._iso_now(),
                    "ttl": "PT30S",
                },
                "message": {},
                "error": {
                    "type": "DOMAIN-ERROR",
                    "code": "40002",
                    "message": f"Simulated seller '{seller.bpp_id}' failed to confirm order.",
                },
            }
            return self._sign_packet(seller=seller, action="on_confirm", payload=cb_payload)

        cb_payload = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_confirm",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "id": seller_order_ref,
                    "state": "Accepted",
                    "provider": {"id": seller.provider_id},
                    "items": quote_dict.get("items", []),
                    "fulfillments": [
                        {
                            "id": f"F-{seller.provider_id}-STD",
                            "type": "Delivery",
                            "state": {"descriptor": {"code": "Pending"}},
                        }
                    ],
                    "quote": {
                        "id": quote_dict.get("quote_ref"),
                        "price": {
                            "currency": "INR",
                            "value": str(quote_dict.get("total_inr", "0.00")),
                        },
                    },
                    "payment": {
                        "status": "PAID",
                        "params": {"transaction_id": payment_ref},
                    },
                }
            },
        }
        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller, action="on_confirm", payload=cb_payload, corrupt_signature=corrupt
        )

    async def simulate_status_for_seller(
        self,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        seller_order_ref: str,
        current_fulfillment_code: str = "Pending",
        simulate_next_state: str | None = None,
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "status")

        next_code = simulate_next_state or current_fulfillment_code
        order_state = "Completed" if next_code == "Order-delivered" else "In-progress"
        if next_code == "Cancelled":
            order_state = "Cancelled"

        cb_payload = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_status",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "id": seller_order_ref,
                    "state": order_state,
                    "provider": {"id": seller.provider_id},
                    "fulfillments": [
                        {
                            "id": f"F-{seller.provider_id}-STD",
                            "type": "Delivery",
                            "state": {"descriptor": {"code": next_code}},
                        }
                    ],
                }
            },
        }
        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller, action="on_status", payload=cb_payload, corrupt_signature=corrupt
        )

    async def simulate_cancel_for_seller(
        self,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        seller_order_ref: str,
        cancellation_reason_id: str,
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "cancel")

        cb_payload = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_cancel",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "id": seller_order_ref,
                    "state": "Cancelled",
                    "provider": {"id": seller.provider_id},
                    "cancellation": {
                        "cancelled_by": bap_context.bap_id,
                        "reason": {"id": cancellation_reason_id},
                    },
                    "fulfillments": [
                        {
                            "id": f"F-{seller.provider_id}-STD",
                            "type": "Delivery",
                            "state": {"descriptor": {"code": "Cancelled"}},
                        }
                    ],
                }
            },
        }
        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller, action="on_cancel", payload=cb_payload, corrupt_signature=corrupt
        )

    async def simulate_update_for_seller(
        self,
        *,
        seller: SimulatedOndcSeller,
        bap_context: BecknContext,
        seller_order_ref: str,
        update_target: str,
        instructions: str,
        faults: OndcSimulationFaults | None = None,
    ) -> SimulatedCallbackPacket:
        await self._maybe_delay(faults)
        if faults and seller.bpp_id in faults.timeout_bpp_ids:
            raise SimulatedSellerTimeoutError(seller.bpp_id, "update")

        cb_payload = {
            "context": {
                "domain": bap_context.domain,
                "country": bap_context.country,
                "city": bap_context.city,
                "action": "on_update",
                "core_version": bap_context.core_version,
                "bap_id": bap_context.bap_id,
                "bap_uri": bap_context.bap_uri,
                "bpp_id": seller.bpp_id,
                "bpp_uri": seller.bpp_uri,
                "transaction_id": bap_context.transaction_id,
                "message_id": bap_context.message_id,
                "timestamp": self._iso_now(),
                "ttl": "PT30S",
            },
            "message": {
                "order": {
                    "id": seller_order_ref,
                    "state": "In-progress",
                    "provider": {"id": seller.provider_id},
                    "update_target": update_target,
                    "updated_instructions": instructions,
                }
            },
        }
        corrupt = bool(faults and seller.bpp_id in faults.invalid_signature_bpp_ids)
        return self._sign_packet(
            seller=seller, action="on_update", payload=cb_payload, corrupt_signature=corrupt
        )
