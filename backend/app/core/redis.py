from __future__ import annotations

import logging
import time
from typing import Any

from redis.asyncio import Redis

from app.core.config import Settings

logger = logging.getLogger(__name__)


class RedisManager:
    """Manages async Redis connections for sessions, caching, and rate limiting."""

    def __init__(self, settings: Settings) -> None:
        self._key_prefix = settings.redis_key_prefix
        self._client: Redis = Redis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )

    @property
    def client(self) -> Redis:
        return self._client

    def namespaced_key(self, module: str, key: str) -> str:
        return f"{self._key_prefix}:{module}:{key}"

    async def check_health(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            pong = await self._client.ping()
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "status": "healthy" if pong else "unhealthy",
                "latency_ms": latency_ms,
                "key_prefix": self._key_prefix,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.warning("Redis health check failed: %s", exc)
            return {
                "status": "unhealthy",
                "latency_ms": latency_ms,
                "key_prefix": self._key_prefix,
                "error": str(exc),
            }

    async def close(self) -> None:
        await self._client.aclose()
