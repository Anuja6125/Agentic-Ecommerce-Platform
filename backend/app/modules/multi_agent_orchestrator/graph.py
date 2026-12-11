from __future__ import annotations

import json
import logging
import re
import time
import uuid
from decimal import Decimal
from typing import Any, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.agents.repository import AgentRepository
from app.domains.users.repository import UserRepository
from app.modules.guardrail_cart_ledger.checkout_service import CheckoutExecutionService
from app.modules.hybrid_catalog_search.search_engine import HybridSearchEngine
from app.modules.indic_voice_multimodal.indic_nlp import (
    LANG_BY_CODE,
    normalize_indic_utterance,
    normalize_language_code,
)
from app.modules.multi_agent_orchestrator.llm import LiteLLMGateway, LLMProviderError
from app.modules.multi_agent_orchestrator.tools import invoke_mcp_tool
from app.modules.post_purchase.service import PostPurchaseService

logger = logging.getLogger(__name__)

AgentIntent = Literal[
    "PRODUCT_SEARCH",
    "PRODUCT_COMPARISON",
    "CART_MANAGEMENT",
    "CHECKOUT",
    "USER_MEMORY",
    "CUSTOMER_SUPPORT",
    "WATCHDOG",
    "ONDC_DISCOVERY",
    "GENERAL",
]

KNOWN_BRANDS = [
    "Nike",
    "Adidas",
    "Puma",
    "Campus",
    "Skechers",
    "Woodland",
    "Fabindia",
    "Levi's",
    "Levis",
    "Allen Solly",
    "Biba",
    "Sony",
    "boAt",
    "Noise",
    "OnePlus",
    "Anker",
    "Logitech",
    "Prestige",
    "Milton",
    "Philips",
    "Borosil",
    "Atomberg",
    "Hawkins",
    "Minimalist",
    "Kama Ayurveda",
    "Cetaphil",
    "The Derma Co",
    "Forest Essentials",
]


class AgentState(TypedDict, total=False):
    """Shared typed LangGraph state across Supervisor and all specialized agents."""

    user_id: str
    session_id: str
    language: str
    message: str
    conversation_history: list[dict[str, Any]]
    user_intent: AgentIntent
    extracted_entities: dict[str, Any]
    user_preferences: dict[str, Any]
    retrieved_products: list[dict[str, Any]]
    comparison: dict[str, Any] | None
    cart: dict[str, Any] | None
    selected_agent: str
    tool_results: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    response: str
    execution_status: str
    mode: str
    model_provider: str
    model_name: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: str | None
    steps_trace: list[dict[str, Any]]
    errors: list[str]


# ---------------------------------------------------------------------------
# Deterministic Entity & Intent Parsing (explicitly labelled Demo Mode)
# ---------------------------------------------------------------------------


def _parse_amount(raw: str) -> Decimal | None:
    cleaned = raw.replace(",", "").strip()
    try:
        return Decimal(cleaned)
    except Exception:
        return None


def _extract_brands(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    for brand in KNOWN_BRANDS:
        if re.search(rf"\b{re.escape(brand.lower())}\b", lowered):
            normalized = "Levi's" if brand.lower() == "levis" else brand
            if normalized not in found:
                found.append(normalized)
    return found


def _extract_entities_deterministic(message: str) -> tuple[AgentIntent, dict[str, Any]]:
    lowered = message.lower().strip()
    entities: dict[str, Any] = {"query": message.strip()}

    # Price bounds: "under ₹2,500", "below 3000", "above 1000", "between 1000 and 5000"
    between_match = re.search(
        r"between\s*(?:₹|rs\.?|inr)?\s*([\d,]+)\s*(?:and|to|-)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)",
        lowered,
    )
    if between_match:
        entities["min_price"] = str(_parse_amount(between_match.group(1)))
        entities["max_price"] = str(_parse_amount(between_match.group(2)))
    else:
        max_match = re.search(
            r"(?:under|below|less than|upto|up to|max|within|budget(?:\s+of)?)\s*"
            r"(?:₹|rs\.?|inr)?\s*([\d,]+)",
            lowered,
        )
        if max_match:
            val = _parse_amount(max_match.group(1))
            if val is not None:
                entities["max_price"] = str(val)

        min_match = re.search(
            r"(?:above|over|more than|min|starting)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)",
            lowered,
        )
        if min_match:
            val = _parse_amount(min_match.group(1))
            if val is not None:
                entities["min_price"] = str(val)

    # Size extraction: "size 9", "UK 9", "size M", "size XL"
    size_match = re.search(
        r"\b(?:uk\s*(\d{1,2})|size\s*(?:is\s*)?(uk\s*\d{1,2}|\d{1,2}|xs|s|m|l|xl|xxl))\b", lowered
    )
    if size_match:
        raw_sz = size_match.group(1) or size_match.group(2)
        if raw_sz:
            raw_sz = raw_sz.strip().upper()
            if raw_sz.isdigit() and int(raw_sz) <= 14:
                entities["size"] = f"UK {raw_sz}"
            else:
                entities["size"] = raw_sz

    brands = _extract_brands(message)
    if brands:
        entities["brands"] = brands
        entities["brand"] = brands[0]

    # Order number extraction e.g. ORD-DEMO-2026-0001
    order_num_match = re.search(r"\b(ORD-[A-Z0-9-]+)\b", message, flags=re.IGNORECASE)
    if order_num_match:
        entities["order_number"] = order_num_match.group(1).upper()

    # Quantity extraction
    qty_match = re.search(r"\b(?:quantity|qty|to)\s*(\d{1,2})\b", lowered)
    if qty_match:
        entities["quantity"] = int(qty_match.group(1))

    # Intent Classification Priority
    if any(
        kw in lowered
        for kw in (
            "remember",
            "save my preference",
            "update my preference",
            "saved preference",
            "my preference",
            "preferences",
            "my shoe size is",
            "my size is",
            "i prefer ",
            "preferred brand",
        )
    ):
        action = (
            "get"
            if any(q in lowered for q in ("what are", "show my pref", "get my pref", "my saved"))
            and "remember" not in lowered
            and "save" not in lowered
            and "update" not in lowered
            else "save"
        )
        entities["memory_action"] = action
        return "USER_MEMORY", entities

    if any(
        kw in lowered
        for kw in (
            "return",
            "refund",
            "cancel",
            "exchange",
            "order status",
            "where is my order",
            "track my order",
            "track order",
            "tracking",
            "my orders",
            "support ticket",
            "grievance",
            "igm",
            "escalate",
            "human support",
            "complaint",
            "damaged",
            "missing item",
            "wrong item",
            "delayed delivery",
            "help with order",
        )
    ):
        if "ticket" in lowered:
            entities["support_action"] = "ticket"
        elif any(
            kw in lowered for kw in ("escalate", "human support", "human agent", "talk to human")
        ):
            entities["support_action"] = "escalate"
        elif any(
            kw in lowered
            for kw in (
                "grievance",
                "igm",
                "complaint",
                "damaged",
                "missing item",
                "wrong item",
                "delayed delivery",
                "broken",
            )
        ):
            if any(q in lowered for q in ("status", "check my grievance", "list grievance")):
                entities["support_action"] = "grievance_status"
            else:
                entities["support_action"] = "grievance"
        elif "cancel" in lowered:
            entities["support_action"] = "cancel"
        elif "exchange" in lowered:
            entities["support_action"] = "exchange"
        elif "refund" in lowered:
            entities["support_action"] = "refund"
        elif "return" in lowered:
            if any(q in lowered for q in ("status", "check return", "my return")):
                entities["support_action"] = "return_status"
            else:
                entities["support_action"] = "return"
        elif any(kw in lowered for kw in ("track", "where is my order", "shipment", "delivery")):
            entities["support_action"] = "track"
        else:
            entities["support_action"] = "status"
        return "CUSTOMER_SUPPORT", entities

    if any(
        kw in lowered
        for kw in (
            "ondc",
            "beckn",
            "open network",
            "ondc seller",
            "ondc offer",
            "ondc network",
        )
    ):
        cleaned_q = re.sub(
            r"\b(ondc|beckn|open network|search|find|show|me|on|across|sellers|offers|products)\b",
            " ",
            lowered,
        )
        cleaned_q = re.sub(r"\s+", " ", cleaned_q).strip()
        entities["ondc_query"] = cleaned_q or "all"
        return "ONDC_DISCOVERY", entities

    if any(
        kw in lowered
        for kw in (
            "price alert",
            "price drop",
            "price history",
            "watchlist",
            "watch rule",
            "restock alert",
            "restock",
            "should i buy",
            "watchdog",
            "why did my alert",
        )
    ):
        return "WATCHDOG", entities

    if any(
        kw in lowered
        for kw in (
            "proceed to checkout",
            "checkout",
            "place order",
            "place my order",
            "confirm order",
            "pay now",
            "payment status",
            "sbx-pay-",
            "buy now",
        )
    ):
        pay_ref_match = re.search(r"\b(SBX-PAY-[A-Z0-9]+)\b", message, flags=re.I)
        if pay_ref_match:
            entities["payment_reference"] = pay_ref_match.group(1).upper()
            entities["checkout_action"] = "payment_status"
        elif any(kw in lowered for kw in ("confirm", "pay now", "bypass", "auto pay")):
            entities["checkout_action"] = "confirm_blocked"
        elif any(kw in lowered for kw in ("validate", "check total", "review checkout")):
            entities["checkout_action"] = "validate"
        else:
            entities["checkout_action"] = "prepare"
        return "CHECKOUT", entities

    if any(
        kw in lowered
        for kw in (
            "cart",
            "add to bag",
            "add to cart",
            "remove from cart",
            "update quantity",
            "change quantity",
        )
    ):
        if any(kw in lowered for kw in ("remove", "delete")):
            entities["cart_action"] = "remove"
        elif any(kw in lowered for kw in ("update", "change", "set quantity")):
            entities["cart_action"] = "update"
        elif "add" in lowered:
            entities["cart_action"] = "add"
        else:
            entities["cart_action"] = "get"
        return "CART_MANAGEMENT", entities

    if any(kw in lowered for kw in ("compare", " vs ", "versus", "difference between")):
        # Split product hints around "and", "vs", "versus", ","
        cleaned_cmp = re.sub(
            r"^(?:please\s+)?(?:compare|difference between)\s+", "", message.strip(), flags=re.I
        )
        parts = [
            p.strip()
            for p in re.split(r"\s+(?:vs\.?|versus|and)\s+|,", cleaned_cmp, flags=re.I)
            if p.strip()
        ]
        if len(parts) >= 2:
            entities["product_names"] = parts[:3]
        elif len(brands) >= 2:
            entities["product_names"] = brands[:3]
        return "PRODUCT_COMPARISON", entities

    if (
        any(
            kw in lowered
            for kw in (
                "shoe",
                "shoes",
                "running",
                "sneaker",
                "kurta",
                "shirt",
                "jeans",
                "headphone",
                "earbud",
                "watch",
                "charger",
                "mouse",
                "cooker",
                "flask",
                "fryer",
                "fan",
                "tawa",
                "serum",
                "sunscreen",
                "trimmer",
                "cleanser",
                "cream",
                "find",
                "search",
                "show",
                "need",
                "looking for",
                "under",
                "buy",
                "recommend",
                "best",
            )
        )
        or brands
    ):
        return "PRODUCT_SEARCH", entities

    return "GENERAL", entities


SUPERVISOR_SYSTEM_PROMPT = """You are the Supervisor Agent for an Indian Agentic Commerce Platform.
Classify the shopper's intent and extract structured entities into STRICT JSON with keys:
- "intent": one of [
    "PRODUCT_SEARCH", "PRODUCT_COMPARISON", "CART_MANAGEMENT",
    "USER_MEMORY", "CUSTOMER_SUPPORT", "GENERAL"
  ]
- "entities": object with optional fields:
  - "query": string
  - "category": string or null
  - "brand": string or null
  - "brands": list of strings
  - "size": string or null (e.g., "UK 9", "L")
  - "min_price": number or null (INR)
  - "max_price": number or null (INR)
  - "product_names": list of 2-3 strings for comparison
  - "cart_action": one of ["get", "add", "remove", "update"]
  - "quantity": integer or null
  - "memory_action": one of ["get", "save"]
  - "support_action": one of ["status", "cancel", "return", "ticket"]
  - "order_number": string or null
Return ONLY valid JSON."""


def _get_runtime_deps(
    config: RunnableConfig,
) -> tuple[
    AsyncSession,
    LiteLLMGateway,
    HybridSearchEngine | None,
    CheckoutExecutionService | None,
]:
    configurable = config.get("configurable", {})
    db_session: AsyncSession = configurable["db_session"]
    llm_gateway: LiteLLMGateway = configurable["llm_gateway"]
    hybrid_engine: HybridSearchEngine | None = configurable.get("hybrid_search_engine")
    checkout_service: CheckoutExecutionService | None = configurable.get("checkout_service")
    return db_session, llm_gateway, hybrid_engine, checkout_service


# ---------------------------------------------------------------------------
# LangGraph Nodes
# ---------------------------------------------------------------------------


async def supervisor_node(state: AgentState, config: RunnableConfig) -> AgentState:
    started = time.perf_counter()
    db_session, llm_gateway, _, _ = _get_runtime_deps(config)
    errors = list(state.get("errors", []))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))

    # Load user preferences from PostgreSQL for context-aware routing & search
    user_prefs: dict[str, Any] = {}
    try:
        pref_out, dur_ms = await invoke_mcp_tool(
            db_session, "get_user_preferences", {"user_id": state["user_id"]}
        )
        user_prefs = pref_out
        tool_results.append(
            {
                "tool_name": "get_user_preferences",
                "input": {"user_id": state["user_id"]},
                "output": pref_out,
                "status": "SUCCESS",
                "duration_ms": dur_ms,
            }
        )
    except Exception as exc:
        errors.append(f"Failed loading user preferences: {exc}")

    prompt_tokens = state.get("prompt_tokens", 0)
    completion_tokens = state.get("completion_tokens", 0)
    total_tokens = state.get("total_tokens", 0)
    estimated_cost = state.get("estimated_cost_usd")
    mode = llm_gateway.mode
    model_provider = "deterministic_demo"
    model_name: str | None = None

    intent: AgentIntent = "GENERAL"
    indic_norm = normalize_indic_utterance(state["message"], hint_language=state.get("language"))
    normalized_message = indic_norm.normalized_text
    entities: dict[str, Any] = {
        "query": normalized_message,
        "original_utterance": indic_norm.original_text,
        "detected_language": indic_norm.detected_language,
    }

    if llm_gateway.is_live_configured:
        try:
            llm_res = await llm_gateway.complete_json(
                system_prompt=SUPERVISOR_SYSTEM_PROMPT,
                user_prompt=json.dumps(
                    {
                        "message": state["message"],
                        "language": state.get("language", "en"),
                        "saved_preferences": {
                            "shoe_size": user_prefs.get("shoe_size"),
                            "preferred_brands": user_prefs.get("preferred_brands"),
                        },
                        "recent_history": state.get("conversation_history", [])[-4:],
                    }
                ),
                expect_json=True,
            )
            mode = llm_res.mode
            model_provider = llm_res.model_provider
            model_name = llm_res.model_name
            prompt_tokens += llm_res.prompt_tokens
            completion_tokens += llm_res.completion_tokens
            total_tokens += llm_res.total_tokens
            if llm_res.estimated_cost_usd is not None:
                estimated_cost = str(llm_res.estimated_cost_usd)

            parsed = llm_res.parsed_json or {}
            raw_intent = str(parsed.get("intent", "GENERAL")).upper()
            valid_intents = {
                "PRODUCT_SEARCH",
                "PRODUCT_COMPARISON",
                "CART_MANAGEMENT",
                "CHECKOUT",
                "USER_MEMORY",
                "CUSTOMER_SUPPORT",
                "WATCHDOG",
                "ONDC_DISCOVERY",
                "GENERAL",
            }
            intent = raw_intent if raw_intent in valid_intents else "GENERAL"  # type: ignore[assignment]
            entities = parsed.get("entities") if isinstance(parsed.get("entities"), dict) else {}
            entities.setdefault("query", state["message"])
        except LLMProviderError as exc:
            err_msg = str(exc)
            errors.append(err_msg)
            dur_ms = int((time.perf_counter() - started) * 1000)
            steps_trace.append(
                {
                    "node_name": "supervisor",
                    "status": "FAILED",
                    "input_json": {"message": state["message"]},
                    "output_json": {"error": err_msg},
                    "tokens_used": 0,
                    "duration_ms": dur_ms,
                    "error_message": err_msg,
                }
            )
            return {
                **state,
                "user_preferences": user_prefs,
                "user_intent": "GENERAL",
                "selected_agent": "supervisor",
                "execution_status": "FAILED",
                "mode": "live_llm",
                "model_provider": "litellm_error",
                "response": (
                    "The configured LLM provider failed to process your request. "
                    "Please check provider credentials/quotas or retry shortly."
                ),
                "tool_results": tool_results,
                "steps_trace": steps_trace,
                "errors": errors,
            }
    else:
        intent, entities = _extract_entities_deterministic(normalized_message)
        entities["original_utterance"] = indic_norm.original_text
        entities["detected_language"] = indic_norm.detected_language

    intent_to_agent = {
        "PRODUCT_SEARCH": "product_discovery",
        "PRODUCT_COMPARISON": "product_comparison",
        "CART_MANAGEMENT": "shopping_cart",
        "CHECKOUT": "checkout_assistant",
        "USER_MEMORY": "user_memory",
        "CUSTOMER_SUPPORT": "customer_support",
        "WATCHDOG": "price_watchdog",
        "ONDC_DISCOVERY": "ondc_advisory",
        "GENERAL": "general_assistant",
    }
    selected_agent = intent_to_agent[intent]
    dur_ms = int((time.perf_counter() - started) * 1000)
    steps_trace.append(
        {
            "node_name": "supervisor",
            "status": "COMPLETED",
            "input_json": {"message": state["message"]},
            "output_json": {
                "intent": intent,
                "selected_agent": selected_agent,
                "entities": entities,
                "mode": mode,
            },
            "tokens_used": total_tokens,
            "duration_ms": dur_ms,
        }
    )

    return {
        **state,
        "user_preferences": user_prefs,
        "user_intent": intent,
        "extracted_entities": entities,
        "selected_agent": selected_agent,
        "mode": mode,
        "model_provider": model_provider,
        "model_name": model_name,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": estimated_cost,
        "tool_results": tool_results,
        "steps_trace": steps_trace,
        "errors": errors,
    }


def _route_from_supervisor(state: AgentState) -> str:
    if state.get("execution_status") == "FAILED":
        return "finalize_response"
    return state.get("selected_agent", "general_assistant")


async def product_discovery_node(state: AgentState, config: RunnableConfig) -> AgentState:
    started = time.perf_counter()
    db_session, _, hybrid_engine, _ = _get_runtime_deps(config)
    entities = dict(state.get("extracted_entities", {}))
    prefs = state.get("user_preferences", {})
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))

    query = entities.get("query") or state["message"]
    size_filter = entities.get("size")
    used_saved_size = False

    # Leverage saved user preferences when searching footwear/apparel if size wasn't specified
    if not size_filter and any(w in query.lower() for w in ("shoe", "shoes", "running", "sneaker")):
        if prefs.get("shoe_size"):
            size_filter = prefs["shoe_size"]
            used_saved_size = True

    search_args: dict[str, Any] = {
        "query": query,
        "category": entities.get("category"),
        "brand": entities.get("brand"),
        "size": size_filter,
        "min_price": entities.get("min_price"),
        "max_price": entities.get("max_price"),
        "preferred_brands": prefs.get("preferred_brands") or [],
        "limit": 5,
    }
    search_args = {k: v for k, v in search_args.items() if v is not None}

    try:
        out, dur_ms = await invoke_mcp_tool(
            db_session,
            "search_catalog",
            search_args,
            search_engine=hybrid_engine,
        )
        tool_results.append(
            {
                "tool_name": "search_catalog",
                "input": search_args,
                "output": {
                    "total_matches": out["total_matches"],
                    "returned": len(out["products"]),
                    "semantic_mode": (out.get("search_metadata") or {}).get("semantic_mode"),
                },
                "status": "SUCCESS",
                "duration_ms": dur_ms,
            }
        )

        # If implicit saved size yielded zero matches, retry without implicit size filter
        if not out["products"] and used_saved_size:
            relaxed_args = {k: v for k, v in search_args.items() if k != "size"}
            out, dur_ms2 = await invoke_mcp_tool(
                db_session,
                "search_catalog",
                relaxed_args,
                search_engine=hybrid_engine,
            )
            tool_results.append(
                {
                    "tool_name": "search_catalog",
                    "input": relaxed_args,
                    "output": {
                        "total_matches": out["total_matches"],
                        "returned": len(out["products"]),
                    },
                    "status": "SUCCESS",
                    "duration_ms": dur_ms2,
                }
            )

        products = out["products"]
        actions = [
            {
                "type": "ADD_TO_CART",
                "label": f"Add {p['name']} ({p['variant_name']}) — ₹{p['selling_price']}",
                "payload": {
                    "merchant_id": p["merchant_id"],
                    "product_variant_id": p["variant_id"],
                    "quantity": 1,
                },
            }
            for p in products[:5]
        ]

        if products:
            lines = [f"Found {len(products)} matching product(s) from our live catalog:"]
            for idx, p in enumerate(products, start=1):
                lines.append(
                    f"{idx}. {p['name']} ({p['variant_name']}) — ₹{p['selling_price']} "
                    f"(MRP ₹{p['mrp']}, {p['average_rating']}★, Seller: {p['merchant_name']})"
                )
            if used_saved_size and size_filter:
                lines.append(f"Applied your saved shoe size preference ({size_filter}).")
            response_text = "\n".join(lines)
        else:
            response_text = (
                "No in-stock products matched all of your current filters. "
                "Try relaxing your price ceiling, size, or brand filter."
            )

        steps_trace.append(
            {
                "node_name": "product_discovery",
                "status": "COMPLETED",
                "input_json": search_args,
                "output_json": {"returned_products": len(products)},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "retrieved_products": products,
            "actions": actions,
            "response": response_text,
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"Product discovery failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "product_discovery",
                "status": "FAILED",
                "input_json": search_args,
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "retrieved_products": [],
            "response": "Unable to complete catalog search right now.",
            "execution_status": "FAILED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def product_comparison_node(state: AgentState, config: RunnableConfig) -> AgentState:
    started = time.perf_counter()
    db_session, _, hybrid_engine, _ = _get_runtime_deps(config)
    entities = dict(state.get("extracted_entities", {}))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))

    product_names = entities.get("product_names") or entities.get("brands") or []
    product_ids = entities.get("product_ids") or []
    if not product_ids and len(product_names) < 2 and state.get("retrieved_products"):
        product_ids = [p["product_id"] for p in state["retrieved_products"][:3]]

    cmp_args: dict[str, Any] = {"max_items": 3}
    if product_ids:
        cmp_args["product_ids"] = product_ids[:3]
    elif product_names:
        cmp_args["product_names"] = product_names[:3]
    else:
        # Fallback: compare top 2 running shoes / matching items from catalog
        cmp_args["product_names"] = ["Nike Pegasus", "Puma Velocity"]

    try:
        out, dur_ms = await invoke_mcp_tool(db_session, "compare_products", cmp_args)
        tool_results.append(
            {
                "tool_name": "compare_products",
                "input": cmp_args,
                "output": {"compared_count": out["compared_count"]},
                "status": "SUCCESS",
                "duration_ms": dur_ms,
            }
        )
        lines = [out["summary"]]
        for item in out["items"]:
            pros = "; ".join(item["pros"][:2])
            cons = "; ".join(item["cons"][:1])
            lines.append(
                f"• {item['name']} — Best Price ₹{item['best_price_inr']} "
                f"({item['best_merchant_name']}), "
                f"{item['average_rating']}★ | Pros: {pros} | Cons: {cons}"
            )

        steps_trace.append(
            {
                "node_name": "product_comparison",
                "status": "COMPLETED",
                "input_json": cmp_args,
                "output_json": {"compared_count": out["compared_count"]},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "comparison": out,
            "response": "\n".join(lines),
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"Comparison failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "product_comparison",
                "status": "FAILED",
                "input_json": cmp_args,
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "comparison": None,
            "response": (
                "Could not find at least 2 matching products to compare. "
                "Please specify 2-3 product names or brands "
                "(e.g., 'Compare Nike Pegasus and Puma Velocity')."
            ),
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def shopping_cart_node(state: AgentState, config: RunnableConfig) -> AgentState:
    started = time.perf_counter()
    db_session, _, hybrid_engine, _ = _get_runtime_deps(config)
    entities = dict(state.get("extracted_entities", {}))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))
    user_id = state["user_id"]
    action = entities.get("cart_action", "get")

    try:
        cart_out: dict[str, Any]
        response_prefix = ""

        if action == "add":
            # Resolve variant/merchant either from explicit entities or catalog search
            variant_id = entities.get("product_variant_id")
            merchant_id = entities.get("merchant_id")
            quantity = int(entities.get("quantity") or 1)

            if not variant_id or not merchant_id:
                search_q = re.sub(
                    r"\b(add|to|my|cart|bag|please|quantity|qty)\b",
                    "",
                    state["message"],
                    flags=re.I,
                ).strip()
                search_out, s_dur = await invoke_mcp_tool(
                    db_session,
                    "search_catalog",
                    {"query": search_q or state["message"], "limit": 1},
                )
                tool_results.append(
                    {
                        "tool_name": "search_catalog",
                        "input": {"query": search_q or state["message"], "limit": 1},
                        "output": {"returned": len(search_out["products"])},
                        "status": "SUCCESS",
                        "duration_ms": s_dur,
                    }
                )
                if not search_out["products"]:
                    raise AppError(
                        "No matching in-stock product found to add to cart.",
                        error_code="PRODUCT_NOT_FOUND",
                    )
                chosen = search_out["products"][0]
                variant_id = chosen["variant_id"]
                merchant_id = chosen["merchant_id"]
                response_prefix = (
                    f"Added {chosen['name']} ({chosen['variant_name']}) to your cart. "
                )

            add_args = {
                "user_id": user_id,
                "merchant_id": merchant_id,
                "product_variant_id": variant_id,
                "quantity": quantity,
            }
            cart_out, dur_ms = await invoke_mcp_tool(db_session, "add_to_cart", add_args)
            tool_results.append(
                {
                    "tool_name": "add_to_cart",
                    "input": add_args,
                    "output": {
                        "total_amount": cart_out["total_amount"],
                        "items": len(cart_out["items"]),
                    },
                    "status": "SUCCESS",
                    "duration_ms": dur_ms,
                }
            )
        elif action == "remove":
            current_cart, g_dur = await invoke_mcp_tool(
                db_session, "get_cart", {"user_id": user_id}
            )
            tool_results.append(
                {
                    "tool_name": "get_cart",
                    "input": {"user_id": user_id},
                    "output": {"items": len(current_cart["items"])},
                    "status": "SUCCESS",
                    "duration_ms": g_dur,
                }
            )
            item_id = entities.get("item_id")
            if not item_id and current_cart["items"]:
                lowered = state["message"].lower()
                matched = next(
                    (
                        i["id"]
                        for i in current_cart["items"]
                        if any(
                            tok in i["product_name_snapshot"].lower()
                            for tok in lowered.split()
                            if len(tok) > 3
                        )
                    ),
                    current_cart["items"][-1]["id"],
                )
                item_id = matched

            if item_id:
                cart_out, dur_ms = await invoke_mcp_tool(
                    db_session, "remove_from_cart", {"item_id": item_id}
                )
                tool_results.append(
                    {
                        "tool_name": "remove_from_cart",
                        "input": {"item_id": item_id},
                        "output": {"items": len(cart_out["items"])},
                        "status": "SUCCESS",
                        "duration_ms": dur_ms,
                    }
                )
                response_prefix = "Removed the item from your cart. "
            else:
                cart_out = current_cart
                response_prefix = "Your cart is already empty. "
        elif action == "update":
            current_cart, g_dur = await invoke_mcp_tool(
                db_session, "get_cart", {"user_id": user_id}
            )
            tool_results.append(
                {
                    "tool_name": "get_cart",
                    "input": {"user_id": user_id},
                    "output": {"items": len(current_cart["items"])},
                    "status": "SUCCESS",
                    "duration_ms": g_dur,
                }
            )
            qty = int(entities.get("quantity") or 1)
            item_id = entities.get("item_id") or (
                current_cart["items"][0]["id"] if current_cart["items"] else None
            )
            if item_id:
                cart_out, dur_ms = await invoke_mcp_tool(
                    db_session,
                    "update_cart_quantity",
                    {"item_id": item_id, "quantity": qty},
                )
                tool_results.append(
                    {
                        "tool_name": "update_cart_quantity",
                        "input": {"item_id": item_id, "quantity": qty},
                        "output": {"total_amount": cart_out["total_amount"]},
                        "status": "SUCCESS",
                        "duration_ms": dur_ms,
                    }
                )
                response_prefix = f"Updated cart quantity to {qty}. "
            else:
                cart_out = current_cart
                response_prefix = "Your cart has no items to update. "
        else:
            cart_out, dur_ms = await invoke_mcp_tool(db_session, "get_cart", {"user_id": user_id})
            tool_results.append(
                {
                    "tool_name": "get_cart",
                    "input": {"user_id": user_id},
                    "output": {
                        "total_amount": cart_out["total_amount"],
                        "items": len(cart_out["items"]),
                    },
                    "status": "SUCCESS",
                    "duration_ms": dur_ms,
                }
            )

        if cart_out["items"]:
            response_text = (
                f"{response_prefix}Your universal cart has {len(cart_out['items'])} item(s) "
                f"across {cart_out['merchant_count']} merchant(s) — "
                f"Subtotal: ₹{cart_out['subtotal_amount']}, "
                f"GST: ₹{cart_out['gst_amount']}, Delivery: ₹{cart_out['delivery_charge']}, "
                f"Total: ₹{cart_out['total_amount']}."
            )
        else:
            response_text = f"{response_prefix}Your universal cart is currently empty."

        steps_trace.append(
            {
                "node_name": "shopping_cart",
                "status": "COMPLETED",
                "input_json": {"action": action},
                "output_json": {
                    "item_count": len(cart_out["items"]),
                    "total": cart_out["total_amount"],
                },
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "cart": cart_out,
            "response": response_text,
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"Cart operation failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "shopping_cart",
                "status": "FAILED",
                "input_json": {"action": action},
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "response": f"Could not complete the cart update: {exc}",
            "execution_status": "FAILED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def user_memory_node(state: AgentState, config: RunnableConfig) -> AgentState:
    started = time.perf_counter()
    db_session, _, hybrid_engine, _ = _get_runtime_deps(config)
    entities = dict(state.get("extracted_entities", {}))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))
    user_id = state["user_id"]
    action = entities.get("memory_action", "get")

    try:
        if action == "save":
            save_args: dict[str, Any] = {"user_id": user_id}
            if entities.get("size"):
                sz = str(entities["size"])
                if sz.upper().startswith("UK") or sz.isdigit():
                    save_args["shoe_size"] = sz
                else:
                    save_args["clothing_sizes"] = {"top": sz}
            if entities.get("brands"):
                save_args["preferred_brands"] = entities["brands"]
            elif entities.get("brand"):
                save_args["preferred_brands"] = [entities["brand"]]
            if entities.get("category"):
                save_args["preferred_categories"] = [entities["category"]]
            if entities.get("max_price"):
                save_args["budget_max_inr"] = entities["max_price"]
            if entities.get("min_price"):
                save_args["budget_min_inr"] = entities["min_price"]

            pref_out, dur_ms = await invoke_mcp_tool(db_session, "save_user_preferences", save_args)
            tool_results.append(
                {
                    "tool_name": "save_user_preferences",
                    "input": save_args,
                    "output": {
                        "shoe_size": pref_out["shoe_size"],
                        "preferred_brands": pref_out["preferred_brands"],
                    },
                    "status": "SUCCESS",
                    "duration_ms": dur_ms,
                }
            )
            response_text = (
                f"Saved your shopping preferences in PostgreSQL: "
                f"Shoe Size={pref_out['shoe_size'] or 'Not set'}, "
                f"Preferred Brands={', '.join(pref_out['preferred_brands']) or 'None'}, "
                f"Budget Max=₹{pref_out['budget_max_inr'] or 'No cap'}."
            )
        else:
            pref_out = state.get("user_preferences") or {}
            if not pref_out:
                pref_out, dur_ms = await invoke_mcp_tool(
                    db_session, "get_user_preferences", {"user_id": user_id}
                )
                tool_results.append(
                    {
                        "tool_name": "get_user_preferences",
                        "input": {"user_id": user_id},
                        "output": {"shoe_size": pref_out["shoe_size"]},
                        "status": "SUCCESS",
                        "duration_ms": dur_ms,
                    }
                )
            response_text = (
                f"Here are your saved preferences for {pref_out.get('full_name', 'your account')}: "
                f"Shoe Size={pref_out.get('shoe_size') or 'Not set'}, "
                f"Clothing Sizes={pref_out.get('clothing_sizes') or {}}, "
                f"Preferred Brands={', '.join(pref_out.get('preferred_brands') or []) or 'None'}, "
                f"Budget Max=₹{pref_out.get('budget_max_inr') or 'No cap'}."
            )

        steps_trace.append(
            {
                "node_name": "user_memory",
                "status": "COMPLETED",
                "input_json": {"action": action},
                "output_json": {"shoe_size": pref_out.get("shoe_size")},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "user_preferences": pref_out,
            "response": response_text,
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"User memory operation failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "user_memory",
                "status": "FAILED",
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "response": f"Unable to update or fetch your preferences: {exc}",
            "execution_status": "FAILED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def customer_support_node(state: AgentState, config: RunnableConfig) -> AgentState:
    """Customer Resolution Agent: deterministic post-purchase triage with strict guardrails."""
    started = time.perf_counter()
    db_session, _, _, _ = _get_runtime_deps(config)
    post_purchase_svc: PostPurchaseService | None = config.get("configurable", {}).get(
        "post_purchase_service"
    )
    entities = dict(state.get("extracted_entities", {}))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))
    actions = list(state.get("actions", []))
    user_id = state["user_id"]
    support_action = entities.get("support_action", "status")

    try:
        order_args: dict[str, Any] = {"user_id": user_id}
        if entities.get("order_number"):
            order_args["order_number"] = entities["order_number"]

        orders_out, o_dur = await invoke_mcp_tool(db_session, "get_order_status", order_args)
        tool_results.append(
            {
                "tool_name": "get_order_status",
                "input": order_args,
                "output": {"order_count": len(orders_out["orders"])},
                "status": "SUCCESS",
                "duration_ms": o_dur,
            }
        )
        orders = orders_out["orders"]
        latest_order = orders[0] if orders else None

        if support_action == "ticket":
            ticket_args = {
                "user_id": user_id,
                "order_id": latest_order["order_id"] if latest_order else None,
                "category": "ORDER_SUPPORT",
                "subject": f"Customer Support Request: {state['message'][:80]}",
                "description": state["message"],
                "priority": "HIGH" if "damaged" in state["message"].lower() else "MEDIUM",
            }
            tkt_out, t_dur = await invoke_mcp_tool(db_session, "create_support_ticket", ticket_args)
            tool_results.append(
                {
                    "tool_name": "create_support_ticket",
                    "input": ticket_args,
                    "output": tkt_out,
                    "status": "SUCCESS",
                    "duration_ms": t_dur,
                }
            )
            response_text = (
                f"Created support ticket {tkt_out['ticket_number']} "
                f"(Priority: {tkt_out['priority']}, Status: {tkt_out['status']}). "
                "Our support team will follow up shortly."
            )
        elif support_action == "escalate":
            esc_args = {
                "user_id": user_id,
                "order_id": latest_order["order_id"] if latest_order else None,
                "reason": state["message"],
                "category": "HUMAN_ESCALATION",
            }
            esc_out, e_dur = await invoke_mcp_tool(
                db_session,
                "escalate_to_human_support",
                esc_args,
                post_purchase_service=post_purchase_svc,
            )
            tool_results.append(
                {
                    "tool_name": "escalate_to_human_support",
                    "input": esc_args,
                    "output": esc_out,
                    "status": "SUCCESS",
                    "duration_ms": e_dur,
                }
            )
            response_text = (
                f"Escalated your request to our human resolution desk "
                f"(Ticket: {esc_out['ticket_number']}, Priority: {esc_out['priority']})."
            )
        elif support_action == "cancel":
            if latest_order is None:
                response_text = "No matching orders were found on your account to cancel."
            else:
                cancel_args = {
                    "user_id": user_id,
                    "order_id": latest_order["order_id"],
                    "reason": state["message"],
                    "explicit_user_confirmation": False,
                }
                c_out, c_dur = await invoke_mcp_tool(
                    db_session,
                    "request_order_cancellation",
                    cancel_args,
                    post_purchase_service=post_purchase_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "request_order_cancellation",
                        "input": cancel_args,
                        "output": c_out,
                        "status": "DENIED" if c_out["confirmation_required"] else "SUCCESS",
                        "duration_ms": c_dur,
                    }
                )
                response_text = c_out["message"]
                if c_out["confirmation_required"]:
                    actions.append(
                        {
                            "type": "CONFIRM_CANCELLATION_REQUIRED",
                            "label": (
                                f"Review & Confirm Cancellation ({latest_order['order_number']})"
                            ),
                            "payload": {
                                "order_id": latest_order["order_id"],
                                "order_number": latest_order["order_number"],
                                "refundable_amount": str(c_out["refundable_amount"]),
                            },
                        }
                    )
        elif support_action in {"return", "exchange"}:
            if latest_order is None:
                response_text = (
                    "No matching orders were found on your account for return or exchange."
                )
            else:
                elig_out, el_dur = await invoke_mcp_tool(
                    db_session,
                    "check_return_eligibility",
                    {"user_id": user_id, "order_id": latest_order["order_id"]},
                    post_purchase_service=post_purchase_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "check_return_eligibility",
                        "input": {"user_id": user_id, "order_id": latest_order["order_id"]},
                        "output": {"eligible": elig_out["eligible"], "reason": elig_out["reason"]},
                        "status": "SUCCESS",
                        "duration_ms": el_dur,
                    }
                )
                if not elig_out["eligible"]:
                    response_text = (
                        f"Order {latest_order['order_number']} is not currently eligible for "
                        f"{support_action}: {elig_out['reason']}"
                    )
                else:
                    response_text = (
                        f"Order {latest_order['order_number']} is eligible for {support_action}. "
                        f"Explicit user authorization and confirmation is required in the Orders "
                        f"UI to select the item/reason and submit your {support_action} request."
                    )
                    actions.append(
                        {
                            "type": (
                                "CONFIRM_EXCHANGE_REQUIRED"
                                if support_action == "exchange"
                                else "CONFIRM_RETURN_REQUIRED"
                            ),
                            "label": (
                                f"Open Order {latest_order['order_number']} "
                                f"to Confirm {support_action.title()}"
                            ),
                            "payload": {
                                "order_id": latest_order["order_id"],
                                "order_number": latest_order["order_number"],
                            },
                        }
                    )
        elif support_action == "return_status":
            if latest_order is None:
                response_text = "No orders were found on your account."
            else:
                r_out, r_dur = await invoke_mcp_tool(
                    db_session,
                    "get_return_status",
                    {"user_id": user_id, "order_id": latest_order["order_id"]},
                    post_purchase_service=post_purchase_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "get_return_status",
                        "input": {"user_id": user_id, "order_id": latest_order["order_id"]},
                        "output": {"count": len(r_out["returns"])},
                        "status": "SUCCESS",
                        "duration_ms": r_dur,
                    }
                )
                if not r_out["returns"]:
                    response_text = (
                        "No return or exchange requests found for "
                        f"order {latest_order['order_number']}."
                    )
                else:
                    lines = [f"Return/Exchange requests for {latest_order['order_number']}:"]
                    for ret in r_out["returns"]:
                        awb_part = (
                            f" | Pickup AWB: {ret['pickup_tracking_number']} (simulated)"
                            if ret.get("pickup_tracking_number")
                            else ""
                        )
                        lines.append(
                            f"• {ret['return_number']} ({ret['return_type']}) "
                            f"— Status: {ret['status']}{awb_part}"
                        )
                    response_text = "\n".join(lines)
        elif support_action == "refund":
            if latest_order is None:
                response_text = "No orders were found on your account to check refund status."
            else:
                rf_out, rf_dur = await invoke_mcp_tool(
                    db_session,
                    "get_refund_status",
                    {"user_id": user_id, "order_id": latest_order["order_id"]},
                    post_purchase_service=post_purchase_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "get_refund_status",
                        "input": {"user_id": user_id, "order_id": latest_order["order_id"]},
                        "output": {"count": len(rf_out["refunds"])},
                        "status": "SUCCESS",
                        "duration_ms": rf_dur,
                    }
                )
                if not rf_out["refunds"]:
                    response_text = (
                        "No refunds have been initiated yet for "
                        f"order {latest_order['order_number']}. "
                        "Refunds above ₹5,000 require human operations approval and "
                        "all settlements run through the deterministic refund engine."
                    )
                else:
                    lines = [f"Refund status for order {latest_order['order_number']}:"]
                    for rf in rf_out["refunds"]:
                        approval_note = (
                            " (Awaiting human approval > ₹5,000 / risk review)"
                            if rf["requires_human_approval"]
                            and rf["approval_status"] == "PENDING_HUMAN_APPROVAL"
                            else ""
                        )
                        lines.append(
                            f"• ₹{rf['amount']} — Status: {rf['status']} | "
                            f"Approval: {rf['approval_status']}{approval_note}"
                        )
                    response_text = "\n".join(lines)
        elif support_action == "grievance":
            if latest_order is None:
                response_text = (
                    "No orders were found on your account to file an ONDC IGM grievance."
                )
            else:
                msg_low = state["message"].lower()
                category = "OTHER"
                if "damaged" in msg_low or "broken" in msg_low:
                    category = "DAMAGED_PRODUCT"
                elif "missing" in msg_low:
                    category = "MISSING_ITEM"
                elif "wrong" in msg_low or "incorrect" in msg_low:
                    category = "INCORRECT_PRODUCT"
                elif "delay" in msg_low:
                    category = "DELAYED_DELIVERY"
                elif "refund" in msg_low:
                    category = "REFUND_DELAY"

                g_args = {
                    "user_id": user_id,
                    "order_id": latest_order["order_id"],
                    "category": category,
                    "description": state["message"],
                }
                g_out, g_dur = await invoke_mcp_tool(
                    db_session,
                    "create_grievance",
                    g_args,
                    post_purchase_service=post_purchase_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "create_grievance",
                        "input": g_args,
                        "output": {
                            "issue_number": g_out["issue_number"],
                            "status": g_out["status"],
                            "simulated": g_out["simulated"],
                        },
                        "status": "SUCCESS",
                        "duration_ms": g_dur,
                    }
                )
                response_text = (
                    f"Opened ONDC IGM-compatible grievance {g_out['issue_number']} "
                    f"(Category: {g_out['category']}, Status: {g_out['status']}, "
                    f"Simulated Local IGM Ref: {g_out['external_igm_id']}). "
                    f"Response due by {g_out['response_due_at']}. "
                    "(Simulated local IGM adapter — not submitted to a live ONDC network node.)"
                )
        elif support_action == "grievance_status":
            g_out, g_dur = await invoke_mcp_tool(
                db_session,
                "get_grievance_status",
                {
                    "user_id": user_id,
                    "order_id": latest_order["order_id"] if latest_order else None,
                },
                post_purchase_service=post_purchase_svc,
            )
            tool_results.append(
                {
                    "tool_name": "get_grievance_status",
                    "input": {"user_id": user_id},
                    "output": {"total": g_out["total"]},
                    "status": "SUCCESS",
                    "duration_ms": g_dur,
                }
            )
            if not g_out["issues"]:
                response_text = "No open or past ONDC IGM grievances found on your account."
            else:
                lines = [f"Found {g_out['total']} grievance issue(s) (simulated local IGM):"]
                for iss in g_out["issues"][:5]:
                    lines.append(
                        f"• {iss['issue_number']} ({iss['category']}) — Status: {iss['status']} "
                        f"| Resolution due: {iss['resolution_due_at']}"
                    )
                response_text = "\n".join(lines)
        elif support_action == "track" and latest_order is not None:
            trk_out, trk_dur = await invoke_mcp_tool(
                db_session,
                "track_order",
                {"user_id": user_id, "order_id": latest_order["order_id"]},
                post_purchase_service=post_purchase_svc,
            )
            tool_results.append(
                {
                    "tool_name": "track_order",
                    "input": {"user_id": user_id, "order_id": latest_order["order_id"]},
                    "output": {
                        "order_status": trk_out["order_status"],
                        "shipments": len(trk_out["shipments"]),
                    },
                    "status": "SUCCESS",
                    "duration_ms": trk_dur,
                }
            )
            lines = [
                f"Tracking for order {trk_out['order_number']} — Status: {trk_out['order_status']} "
                "(Simulated local tracking):"
            ]
            for s in trk_out["shipments"]:
                eta = s.get("estimated_delivery_at") or "TBD"
                lines.append(
                    f"• Shipment ({s.get('merchant_name') or 'Merchant'}): {s['status']} | "
                    f"{s.get('carrier_name')} {s.get('tracking_number')} | ETA: {eta}"
                )
            if trk_out["timeline"]:
                latest_ev = trk_out["timeline"][-1]
                loc = latest_ev.get("location") or "Hub"
                lines.append(f"Latest event: {latest_ev['event_type']} at {loc}.")
            response_text = "\n".join(lines)
        else:
            if not orders:
                response_text = "You currently have no orders on file."
            else:
                lines = [f"Found {len(orders)} order(s) on your account:"]
                for o in orders[:3]:
                    ship_info = ""
                    if o["shipments"]:
                        s = o["shipments"][0]
                        ship_info = (
                            f" | Shipment: {s['status']} "
                            f"({s['carrier_name']} {s['tracking_number']})"
                        )
                    lines.append(
                        f"• {o['order_number']} — Status: {o['status']}, "
                        f"Total: ₹{o['total_amount']}{ship_info}"
                    )
                response_text = "\n".join(lines)

        steps_trace.append(
            {
                "node_name": "customer_support",
                "status": "COMPLETED",
                "input_json": {"support_action": support_action},
                "output_json": {"orders_checked": len(orders)},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "actions": actions,
            "response": response_text,
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"Support agent failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "customer_support",
                "status": "FAILED",
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "response": f"Unable to complete your support request: {exc}",
            "execution_status": "FAILED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def checkout_assistant_node(state: AgentState, config: RunnableConfig) -> AgentState:
    """Prepare and explain checkout deterministically; NEVER confirm or trigger payments."""
    started = time.perf_counter()
    db_session, _, _, checkout_svc = _get_runtime_deps(config)
    entities = dict(state.get("extracted_entities", {}))
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    errors = list(state.get("errors", []))
    user_id = state["user_id"]
    action = entities.get("checkout_action", "prepare")

    try:
        if action == "payment_status" and entities.get("payment_reference"):
            pay_ref = entities["payment_reference"]
            out, dur_ms = await invoke_mcp_tool(
                db_session,
                "get_payment_status",
                {"payment_reference": pay_ref},
                checkout_service=checkout_svc,
            )
            tool_results.append(
                {
                    "tool_name": "get_payment_status",
                    "input": {"payment_reference": pay_ref},
                    "output": {"status": out["status"], "order_id": out.get("order_id")},
                    "status": "SUCCESS",
                    "duration_ms": dur_ms,
                }
            )
            response_text = (
                f"Sandbox payment {pay_ref} is '{out['status']}' "
                f"(INR {out['amount_inr']}). "
                + (
                    f"Order created: {out['order_number']}."
                    if out.get("order_number")
                    else "No order has been finalized yet."
                )
            )
            steps_trace.append(
                {
                    "node_name": "checkout_assistant",
                    "status": "COMPLETED",
                    "input_json": {"action": action},
                    "output_json": {"payment_status": out["status"]},
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                }
            )
            return {
                **state,
                "response": response_text,
                "execution_status": "COMPLETED",
                "tool_results": tool_results,
                "steps_trace": steps_trace,
                "errors": errors,
            }

        # Always run deterministic PostgreSQL checkout validation first
        val_out, val_dur = await invoke_mcp_tool(
            db_session,
            "validate_checkout",
            {"user_id": user_id},
            checkout_service=checkout_svc,
        )
        tool_results.append(
            {
                "tool_name": "validate_checkout",
                "input": {"user_id": user_id},
                "output": {
                    "valid": val_out["valid"],
                    "payable_total_inr": val_out["totals"]["payable_total_inr"],
                },
                "status": "SUCCESS",
                "duration_ms": val_dur,
            }
        )

        if not val_out["valid"]:
            err_lines = "; ".join(e["message"] for e in val_out.get("errors", []))
            response_text = f"Checkout validation found issues: {err_lines}"
            actions: list[dict[str, Any]] = []
        else:
            # Create immutable snapshot awaiting explicit shopper confirmation
            idem_key = f"agent_chk_{state['session_id']}_{val_out['cart_version']}"
            chk_out, chk_dur = await invoke_mcp_tool(
                db_session,
                "create_checkout_session",
                {"user_id": user_id, "idempotency_key": idem_key},
                checkout_service=checkout_svc,
            )
            tool_results.append(
                {
                    "tool_name": "create_checkout_session",
                    "input": {"user_id": user_id, "idempotency_key": idem_key},
                    "output": {
                        "checkout_id": chk_out["checkout_id"],
                        "status": chk_out["status"],
                        "total_amount": chk_out["total_amount"],
                    },
                    "status": "SUCCESS",
                    "duration_ms": chk_dur,
                }
            )

            # Even if user asked agent to "confirm" or "pay now", enforce hard guardrail
            guardrail_note = ""
            if action == "confirm_blocked":
                grd_out, grd_dur = await invoke_mcp_tool(
                    db_session,
                    "confirm_checkout",
                    {
                        "checkout_id": chk_out["checkout_id"],
                        "user_id": user_id,
                        "explicit_user_confirmation": False,
                        "confirmation_actor": "AGENT",
                    },
                    checkout_service=checkout_svc,
                )
                tool_results.append(
                    {
                        "tool_name": "confirm_checkout",
                        "input": {"checkout_id": chk_out["checkout_id"], "actor": "AGENT"},
                        "output": {"blocked_by_guardrail": grd_out["blocked_by_guardrail"]},
                        "status": "DENIED",
                        "duration_ms": grd_dur,
                    }
                )
                guardrail_note = f"\n\nGuardrail: {grd_out['message']}"

            response_text = (
                f"Prepared checkout snapshot {chk_out['checkout_number']} "
                f"(Status: {chk_out['status']}). "
                f"Subtotal: ₹{chk_out['subtotal_amount']}, GST: ₹{chk_out['gst_amount']}, "
                f"Delivery: ₹{chk_out['delivery_charge']}, "
                f"Discount: ₹{chk_out['discount_amount']}, "
                f"Payable Total: ₹{chk_out['total_amount']}. "
                f"Snapshot expires at {chk_out['expires_at']}. "
                "Please open the Checkout page to explicitly confirm your order before payment."
                f"{guardrail_note}"
            )
            actions = [
                {
                    "type": "CONFIRM_CHECKOUT_REQUIRED",
                    "label": (
                        f"Review & Confirm Checkout {chk_out['checkout_number']} "
                        f"(₹{chk_out['total_amount']})"
                    ),
                    "payload": {
                        "checkout_id": chk_out["checkout_id"],
                        "checkout_number": chk_out["checkout_number"],
                        "status": chk_out["status"],
                        "payable_total_inr": chk_out["total_amount"],
                    },
                }
            ]

        steps_trace.append(
            {
                "node_name": "checkout_assistant",
                "status": "COMPLETED",
                "input_json": {"action": action},
                "output_json": {"valid": val_out["valid"]},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "actions": actions,
            "response": response_text,
            "execution_status": "COMPLETED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }
    except Exception as exc:
        err = f"Checkout preparation failed: {exc}"
        errors.append(err)
        steps_trace.append(
            {
                "node_name": "checkout_assistant",
                "status": "FAILED",
                "error_message": err,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        return {
            **state,
            "response": f"Unable to prepare checkout right now: {exc}",
            "execution_status": "FAILED",
            "tool_results": tool_results,
            "steps_trace": steps_trace,
            "errors": errors,
        }


async def price_watchdog_node(state: AgentState, config: RunnableConfig) -> AgentState:
    """Advisory Price-Drop & Restock Watchdog agent (never authorizes purchases or payments)."""
    db_session: AsyncSession = config["configurable"]["db_session"]
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    started = time.perf_counter()

    rec_out, dur_ms = await invoke_mcp_tool(
        db_session,
        "summarize_watchdog_recommendation",
        {"user_id": state["user_id"]},
    )
    tool_results.append(
        {
            "tool_name": "summarize_watchdog_recommendation",
            "arguments": {"user_id": state["user_id"]},
            "result": rec_out,
            "duration_ms": dur_ms,
        }
    )
    steps_trace.append(
        {
            "node_name": "price_watchdog",
            "status": "COMPLETED",
            "input_json": {"user_id": state["user_id"]},
            "output_json": {
                "active_rule_count": rec_out.get("active_rule_count", 0),
                "triggered_rule_count": rec_out.get("triggered_rule_count", 0),
            },
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
    )
    return {
        **state,
        "selected_agent": "price_watchdog",
        "tool_results": tool_results,
        "response": str(rec_out.get("summary") or "Watchlist checked."),
        "actions": [
            {
                "type": "VIEW_WATCHLIST",
                "label": "Open Watchlist & Price History",
                "href": "/watchlist",
                "advisory_only": True,
            }
        ],
        "execution_status": "COMPLETED",
        "steps_trace": steps_trace,
    }


async def ondc_advisory_node(state: AgentState, config: RunnableConfig) -> AgentState:
    """Advisory ONDC Beckn discovery node (searches & compares offers; NEVER confirms or pays)."""
    db_session: AsyncSession = config["configurable"]["db_session"]
    tool_results = list(state.get("tool_results", []))
    steps_trace = list(state.get("steps_trace", []))
    started = time.perf_counter()

    entities = dict(state.get("extracted_entities") or {})
    query = str(entities.get("ondc_query") or entities.get("query") or "all")
    search_args: dict[str, Any] = {
        "user_id": state["user_id"],
        "query": query,
        "city": "std:080",
    }
    if entities.get("max_price") is not None:
        search_args["max_price_inr"] = str(entities["max_price"])

    search_out, dur_ms = await invoke_mcp_tool(
        db_session,
        "ondc_search_offers",
        search_args,
    )
    tool_results.append(
        {
            "tool_name": "ondc_search_offers",
            "arguments": search_args,
            "result": search_out,
            "duration_ms": dur_ms,
        }
    )

    offers = list(search_out.get("offers") or [])
    top_offers = offers[:5]
    sellers_responded = int(search_out.get("sellers_responded") or 0)
    tx_id = str(search_out.get("transaction_id") or "")
    sim_label = (
        "Local ONDC Beckn Simulator (NOT live ONDC network)"
        if search_out.get("simulated", True)
        else "ONDC Sandbox"
    )
    if top_offers:
        lines = [
            f"Found {len(offers)} normalized ONDC seller offers across {sellers_responded} sellers "
            f"(transaction `{tx_id}`, mode: {sim_label}):"
        ]
        for idx, off in enumerate(top_offers, start=1):
            lines.append(
                f"{idx}. {off.get('title')} — ₹{off.get('price_inr')} "
                f"from {off.get('provider_name')} "
                f"(`{off.get('bpp_id')}`, {off.get('estimated_delivery_label')})"
            )
        lines.append(
            "Note: Search offers are NOT inventory reservations or confirmed orders. "
            "To place an order, review the quote and explicitly confirm in the ONDC Checkout flow."
        )
        reply = "\n".join(lines)
    else:
        reply = (
            f"Queried {sellers_responded} ONDC sellers (mode: {sim_label}) for '{query}', "
            "but no matching offers were returned."
        )

    steps_trace.append(
        {
            "node_name": "ondc_advisory",
            "status": "COMPLETED",
            "input_json": search_args,
            "output_json": {
                "transaction_id": tx_id,
                "offer_count": len(offers),
                "sellers_responded": sellers_responded,
                "advisory_only": True,
            },
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
    )
    return {
        **state,
        "selected_agent": "ondc_advisory",
        "tool_results": tool_results,
        "response": reply,
        "actions": [
            {
                "type": "OPEN_ONDC_EXPLORER",
                "label": "Open ONDC Buyer App & Explicit Checkout",
                "href": f"/ondc?tx={tx_id}",
                "transaction_id": tx_id,
                "advisory_only": True,
            }
        ],
        "execution_status": "COMPLETED",
        "steps_trace": steps_trace,
    }


async def general_assistant_node(state: AgentState, config: RunnableConfig) -> AgentState:
    steps_trace = list(state.get("steps_trace", []))
    steps_trace.append(
        {
            "node_name": "general_assistant",
            "status": "COMPLETED",
            "input_json": {"message": state["message"]},
            "output_json": {"routed": "general"},
            "duration_ms": 0,
        }
    )
    return {
        **state,
        "selected_agent": "supervisor",
        "response": (
            "I can help you discover products across Indian merchants, compare prices and specs, "
            "remember your sizes and brand preferences, manage your multi-merchant cart, or track "
            "orders and returns. Try asking: 'I need running shoes under ₹2,500, size 9'."
        ),
        "execution_status": "COMPLETED",
        "steps_trace": steps_trace,
    }


async def finalize_response_node(state: AgentState, config: RunnableConfig) -> AgentState:
    mode = state.get("mode", "deterministic_demo")
    response = state.get("response", "")
    if mode == "deterministic_demo" and "[Deterministic Demo Mode" not in response:
        response = f"{response}\n\n[Deterministic Demo Mode — no external LLM API key configured]"
    return {
        **state,
        "response": response,
        "execution_status": state.get("execution_status") or "COMPLETED",
    }


# ---------------------------------------------------------------------------
# Compiled Multi-Agent Engine with Checkpointing & PostgreSQL Logging
# ---------------------------------------------------------------------------


class MultiAgentCommerceEngine:
    """Supervisor-controlled LangGraph multi-agent engine with PostgreSQL persistence."""

    AGENT_NODES = [
        "supervisor",
        "product_discovery",
        "product_comparison",
        "shopping_cart",
        "checkout_assistant",
        "user_memory",
        "customer_support",
        "price_watchdog",
        "ondc_advisory",
        "general_assistant",
        "finalize_response",
    ]

    def __init__(
        self,
        llm_gateway: LiteLLMGateway,
        hybrid_search_engine: HybridSearchEngine | None = None,
        checkout_service: CheckoutExecutionService | None = None,
        post_purchase_service: PostPurchaseService | None = None,
    ) -> None:
        self._llm_gateway = llm_gateway
        self._hybrid_search_engine = hybrid_search_engine
        self._checkout_service = checkout_service
        self._post_purchase_service = post_purchase_service
        self._checkpointer = MemorySaver()
        self._graph = self._build_graph()

    @property
    def llm_gateway(self) -> LiteLLMGateway:
        return self._llm_gateway

    def _build_graph(self) -> Any:
        builder = StateGraph(AgentState)
        builder.add_node("supervisor", supervisor_node)
        builder.add_node("product_discovery", product_discovery_node)
        builder.add_node("product_comparison", product_comparison_node)
        builder.add_node("shopping_cart", shopping_cart_node)
        builder.add_node("checkout_assistant", checkout_assistant_node)
        builder.add_node("user_memory", user_memory_node)
        builder.add_node("customer_support", customer_support_node)
        builder.add_node("price_watchdog", price_watchdog_node)
        builder.add_node("ondc_advisory", ondc_advisory_node)
        builder.add_node("general_assistant", general_assistant_node)
        builder.add_node("finalize_response", finalize_response_node)

        builder.add_edge(START, "supervisor")
        builder.add_conditional_edges(
            "supervisor",
            _route_from_supervisor,
            {
                "product_discovery": "product_discovery",
                "product_comparison": "product_comparison",
                "shopping_cart": "shopping_cart",
                "checkout_assistant": "checkout_assistant",
                "user_memory": "user_memory",
                "customer_support": "customer_support",
                "price_watchdog": "price_watchdog",
                "ondc_advisory": "ondc_advisory",
                "general_assistant": "general_assistant",
                "finalize_response": "finalize_response",
            },
        )
        for leaf in (
            "product_discovery",
            "product_comparison",
            "shopping_cart",
            "checkout_assistant",
            "user_memory",
            "customer_support",
            "price_watchdog",
            "ondc_advisory",
            "general_assistant",
        ):
            builder.add_edge(leaf, "finalize_response")
        builder.add_edge("finalize_response", END)
        return builder.compile(checkpointer=self._checkpointer)

    async def execute_chat(
        self,
        *,
        db_session: AsyncSession,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        message: str,
        language: str = "en",
    ) -> dict[str, Any]:
        """Run the full multi-agent workflow and persist conversation + execution telemetry."""
        started_at = utc_now()
        started_perf = time.perf_counter()

        # Verify user exists first (fails fast with 404 on invalid user_id)
        user_repo = UserRepository(db_session)
        await user_repo.get_user_by_id(user_id)

        agent_repo = AgentRepository(db_session)
        norm_lang = normalize_language_code(language)
        locale = str(LANG_BY_CODE.get(norm_lang, LANG_BY_CODE["en"])["locale"])
        conv_session = await agent_repo.get_or_create_session(
            session_id=session_id,
            user_id=user_id,
            locale=locale,
        )

        # Build recent history explicitly via async query (never lazy-loads ORM relationships)
        recent_msgs = await agent_repo.list_recent_messages(conv_session.id, limit=10)
        history = [{"role": m.role, "content": m.content} for m in recent_msgs]

        await agent_repo.append_message(
            session_db_id=conv_session.id,
            role="USER",
            content=message,
            language_code=locale,
        )

        initial_state: AgentState = {
            "user_id": str(user_id),
            "session_id": str(conv_session.id),
            "language": language,
            "message": message,
            "conversation_history": history,
            "user_intent": "GENERAL",
            "extracted_entities": {},
            "user_preferences": {},
            "retrieved_products": [],
            "comparison": None,
            "cart": None,
            "selected_agent": "supervisor",
            "tool_results": [],
            "actions": [],
            "response": "",
            "execution_status": "RUNNING",
            "mode": self._llm_gateway.mode,
            "model_provider": "deterministic_demo",
            "model_name": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": None,
            "steps_trace": [],
            "errors": [],
        }

        final_state: AgentState = await self._graph.ainvoke(
            initial_state,
            config={
                "configurable": {
                    "thread_id": str(conv_session.id),
                    "db_session": db_session,
                    "llm_gateway": self._llm_gateway,
                    "hybrid_search_engine": self._hybrid_search_engine,
                    "checkout_service": self._checkout_service,
                    "post_purchase_service": self._post_purchase_service,
                }
            },
        )

        completed_at = utc_now()
        duration_ms = int((time.perf_counter() - started_perf) * 1000)

        await agent_repo.append_message(
            session_db_id=conv_session.id,
            role="ASSISTANT",
            content=final_state.get("response", ""),
            language_code=locale,
            metadata_json={
                "intent": final_state.get("user_intent"),
                "agent": final_state.get("selected_agent"),
                "mode": final_state.get("mode"),
            },
        )

        cost_dec = (
            Decimal(final_state["estimated_cost_usd"])
            if final_state.get("estimated_cost_usd")
            else None
        )
        errors_list = final_state.get("errors", [])
        error_msg = "; ".join(errors_list) if errors_list else None

        execution = await agent_repo.record_execution(
            session_db_id=conv_session.id,
            user_id=user_id,
            agent_name=final_state.get("selected_agent", "supervisor"),
            user_request=message,
            status=final_state.get("execution_status", "COMPLETED"),
            selected_llm=(
                final_state.get("model_name")
                or final_state.get("model_provider")
                or "deterministic_demo"
            ),
            prompt_tokens=final_state.get("prompt_tokens", 0),
            completion_tokens=final_state.get("completion_tokens", 0),
            total_tokens=final_state.get("total_tokens", 0),
            estimated_cost_usd=cost_dec,
            duration_ms=duration_ms,
            error_message=error_msg,
            started_at=started_at,
            completed_at=completed_at,
            steps_trace=final_state.get("steps_trace", []),
            tool_results=final_state.get("tool_results", []),
        )

        return {
            "execution_id": execution.id,
            "session_id": conv_session.id,
            "intent": final_state.get("user_intent", "GENERAL"),
            "agent": final_state.get("selected_agent", "supervisor"),
            "message": final_state.get("response", ""),
            "products": final_state.get("retrieved_products", []),
            "comparison": final_state.get("comparison"),
            "cart": final_state.get("cart"),
            "actions": final_state.get("actions", []),
            "tool_results": final_state.get("tool_results", []),
            "mode": final_state.get("mode", "deterministic_demo"),
            "model_provider": final_state.get("model_provider", "deterministic_demo"),
            "model_name": final_state.get("model_name"),
            "execution_status": final_state.get("execution_status", "COMPLETED"),
            "duration_ms": duration_ms,
            "errors": errors_list,
        }
