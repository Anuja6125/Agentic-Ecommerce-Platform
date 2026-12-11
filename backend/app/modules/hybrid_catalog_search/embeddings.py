from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Literal

import litellm

from app.core.config import Settings
from app.core.redis import RedisManager
from app.db.base import EMBEDDING_DIMENSIONS
from app.modules.multi_agent_orchestrator.llm import detect_provider

logger = logging.getLogger(__name__)
litellm.suppress_debug_info = True


@dataclass(frozen=True)
class EmbeddingResult:
    """Typed embedding vector accompanied by transparent provenance metadata."""

    vector: list[float]
    mode: Literal["live_embedding", "deterministic_fallback"]
    provider: str
    model: str
    cached: bool = False
    fallback_reason: str | None = None


def build_product_canonical_text(
    *,
    name: str,
    brand: str,
    category: str | None,
    short_description: str | None,
    description: str,
    attributes: dict[str, str] | None = None,
) -> str:
    parts = [
        f"Product: {name.strip()}",
        f"Brand: {brand.strip()}",
    ]
    if category:
        parts.append(f"Category: {category.strip()}")
    if short_description:
        parts.append(short_description.strip())
    parts.append(description.strip())
    if attributes:
        attr_str = ", ".join(f"{k}: {v}" for k, v in sorted(attributes.items()))
        parts.append(f"Specifications: {attr_str}")
    return "\n".join(parts)


def compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _deterministic_hash_vector(text: str, dims: int = EMBEDDING_DIMENSIONS) -> list[float]:
    """Generate a repeatable L2-normalized 1536-dim hashed n-gram vector for local demo fallback.

    NOTE: This is a deterministic local lexical-hash projection, NOT a neural embedding model.
    Callers MUST surface mode='deterministic_fallback' transparently whenever this is used.
    """
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    vec = [0.0] * dims
    if not tokens:
        return vec

    features: list[str] = list(tokens)
    for idx in range(len(tokens) - 1):
        features.append(f"{tokens[idx]}_{tokens[idx + 1]}")
    for tok in tokens:
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append(f"tri:{tok[i : i + 3]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        raw_int = int.from_bytes(digest, byteorder="big", signed=False)
        bucket = raw_int % dims
        sign = 1.0 if (raw_int & 1) == 0 else -1.0
        weight = 0.5 if feat.startswith("tri:") else 1.5
        vec[bucket] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


class EmbeddingProvider:
    """Provider-agnostic product & query embedding generator with in-memory + Redis caching."""

    MAX_LOCAL_CACHE = 512

    def __init__(
        self,
        settings: Settings,
        redis_manager: RedisManager | None = None,
    ) -> None:
        self._settings = settings
        self._redis = redis_manager
        self._local_cache: OrderedDict[str, EmbeddingResult] = OrderedDict()

    @property
    def is_live_configured(self) -> bool:
        return self._settings.has_embedding_provider_configured

    def status(self) -> dict[str, Any]:
        return {
            "mode": "live_embedding" if self.is_live_configured else "deterministic_fallback",
            "embedding_model": self._settings.embedding_model or None,
            "configured_providers": self._settings.configured_llm_providers,
            "dimensions": EMBEDDING_DIMENSIONS,
            "cache_entries": len(self._local_cache),
        }

    def _put_local_cache(self, cache_key: str, result: EmbeddingResult) -> None:
        self._local_cache[cache_key] = result
        self._local_cache.move_to_end(cache_key)
        while len(self._local_cache) > self.MAX_LOCAL_CACHE:
            self._local_cache.popitem(last=False)

    async def _get_redis_cached(self, cache_key: str) -> EmbeddingResult | None:
        if self._redis is None:
            return None
        try:
            raw = await self._redis.client.get(
                f"{self._settings.redis_key_prefix}:embedding:{cache_key}"
            )
            if not raw:
                return None
            data = json.loads(raw)
            return EmbeddingResult(
                vector=data["vector"],
                mode=data["mode"],
                provider=data["provider"],
                model=data["model"],
                cached=True,
                fallback_reason=data.get("fallback_reason"),
            )
        except Exception:
            return None

    async def _set_redis_cached(self, cache_key: str, result: EmbeddingResult) -> None:
        if self._redis is None:
            return
        try:
            payload = json.dumps(
                {
                    "vector": result.vector,
                    "mode": result.mode,
                    "provider": result.provider,
                    "model": result.model,
                    "fallback_reason": result.fallback_reason,
                }
            )
            await self._redis.client.setex(
                f"{self._settings.redis_key_prefix}:embedding:{cache_key}",
                3600,
                payload,
            )
        except Exception:
            pass

    async def embed_text(self, text: str) -> EmbeddingResult:
        """Generate or retrieve a cached 1536-dim embedding with transparent fallback."""
        normalized = " ".join(text.split())
        mode_tag = self._settings.embedding_model or "deterministic_local_hash"
        cache_key = compute_text_hash(f"{mode_tag}::{normalized}")

        if cache_key in self._local_cache:
            cached = self._local_cache[cache_key]
            self._local_cache.move_to_end(cache_key)
            return EmbeddingResult(
                vector=cached.vector,
                mode=cached.mode,
                provider=cached.provider,
                model=cached.model,
                cached=True,
                fallback_reason=cached.fallback_reason,
            )

        redis_hit = await self._get_redis_cached(cache_key)
        if redis_hit is not None:
            self._put_local_cache(cache_key, redis_hit)
            return redis_hit

        if self.is_live_configured:
            model_name = self._settings.embedding_model
            provider = detect_provider(model_name)
            kwargs: dict[str, Any] = {"timeout": self._settings.embedding_timeout_seconds}
            if provider == "openai" and self._settings.openai_api_key:
                kwargs["api_key"] = self._settings.openai_api_key
            elif provider == "gemini" and self._settings.gemini_api_key:
                kwargs["api_key"] = self._settings.gemini_api_key
            elif provider == "qwen" and self._settings.qwen_api_key:
                kwargs["api_key"] = self._settings.qwen_api_key
                if self._settings.qwen_api_base:
                    kwargs["api_base"] = self._settings.qwen_api_base

            try:
                resp = await litellm.aembedding(
                    model=model_name,
                    input=[normalized],
                    **kwargs,
                )
                raw_vec = list(resp.data[0]["embedding"])
                if len(raw_vec) != EMBEDDING_DIMENSIONS:
                    # Pad or truncate safely to match pgvector(1536) column width
                    if len(raw_vec) < EMBEDDING_DIMENSIONS:
                        raw_vec = raw_vec + [0.0] * (EMBEDDING_DIMENSIONS - len(raw_vec))
                    else:
                        raw_vec = raw_vec[:EMBEDDING_DIMENSIONS]

                result = EmbeddingResult(
                    vector=[float(x) for x in raw_vec],
                    mode="live_embedding",
                    provider=provider,
                    model=model_name,
                    cached=False,
                    fallback_reason=None,
                )
                self._put_local_cache(cache_key, result)
                await self._set_redis_cached(cache_key, result)
                return result
            except Exception as exc:
                logger.warning("Live embedding provider failed (%s); using fallback", exc)
                fallback = EmbeddingResult(
                    vector=_deterministic_hash_vector(normalized),
                    mode="deterministic_fallback",
                    provider="deterministic_local_hash",
                    model="deterministic-hash-1536d-v1",
                    cached=False,
                    fallback_reason=f"Live embedding provider '{model_name}' failed: {exc}",
                )
                self._put_local_cache(cache_key, fallback)
                return fallback

        fallback = EmbeddingResult(
            vector=_deterministic_hash_vector(normalized),
            mode="deterministic_fallback",
            provider="deterministic_local_hash",
            model="deterministic-hash-1536d-v1",
            cached=False,
            fallback_reason=(
                "No live embedding model/API key configured (EMBEDDING_MODEL); "
                "using deterministic local hash-projection fallback."
            ),
        )
        self._put_local_cache(cache_key, fallback)
        await self._set_redis_cached(cache_key, fallback)
        return fallback


def normalize_product_comparison_fields(
    *,
    attributes: dict[str, str],
    description: str,
    gst_rate_pct: Any,
    hsn_code: str | None = None,
) -> dict[str, str]:
    """Normalize heterogeneous merchant attributes into standard comparison keys."""
    normalized: dict[str, str] = {}
    key_aliases = {
        "fabric": "Material",
        "material": "Material",
        "upper": "Material",
        "surface": "Material",
        "sole": "Sole / Base",
        "outsole": "Sole / Base",
        "base": "Sole / Base",
        "midsole": "Cushioning",
        "cushioning": "Cushioning",
        "battery life": "Battery / Runtime",
        "playback": "Battery / Runtime",
        "runtime": "Battery / Runtime",
        "weight": "Weight",
        "origin": "Origin",
        "fit": "Fit",
        "anc": "Noise Cancellation",
        "power": "Power",
        "power consumption": "Power",
        "protection": "SPF / Protection",
        "spf": "SPF / Protection",
    }

    for raw_k, raw_v in attributes.items():
        clean_k = raw_k.strip()
        clean_v = raw_v.strip()
        if not clean_k or not clean_v:
            continue
        canonical_k = key_aliases.get(clean_k.lower(), clean_k)
        normalized[canonical_k] = clean_v

    # Light deterministic extraction from description if not already present
    if "Weight" not in normalized:
        w_match = re.search(r"\b(\d+(?:\.\d+)?\s*(?:g|grams|kg))\b", description, flags=re.I)
        if w_match:
            normalized["Weight"] = w_match.group(1)

    normalized["GST Rate"] = f"{gst_rate_pct}%"
    if hsn_code:
        normalized["HSN Code"] = hsn_code
    return normalized
