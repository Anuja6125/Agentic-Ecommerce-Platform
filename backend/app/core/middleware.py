from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import Settings, get_settings
from app.core.errors import _build_error_response
from app.core.logging import request_id_ctx_var
from app.modules.autonomous_ops.metrics import get_runtime_metrics

logger = logging.getLogger("app.http")

# Local fixed-window fallback store when Redis is unavailable
_LOCAL_RATE_WINDOWS: dict[str, deque[float]] = defaultdict(deque)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Enforces request size limits, rate limits, correlation IDs, and security headers."""

    async def _check_rate_limit(self, request: Request, settings: Settings) -> bool:
        path = request.url.path
        if path.startswith("/health") or path in {"/docs", "/redoc", "/openapi.json"}:
            return True

        client_ip = request.client.host if request.client else "unknown"
        bucket = f"{client_ip}:{path.split('/')[3] if path.startswith('/api/v1/') else 'root'}"
        limit = int(settings.api_rate_limit_per_minute)
        redis_mgr = getattr(request.app.state, "redis", None)

        if redis_mgr is not None:
            try:
                key = redis_mgr.namespaced_key("rl", f"{bucket}:{int(time.time() // 60)}")
                count = await redis_mgr.client.incr(key)
                if count == 1:
                    await redis_mgr.client.expire(key, 65)
                return int(count) <= limit
            except Exception:
                pass

        now = time.time()
        q = _LOCAL_RATE_WINDOWS[bucket]
        while q and now - q[0] > 60.0:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_ctx_var.set(request_id)
        started_at = time.perf_counter()
        settings: Settings = getattr(request.app.state, "settings", None) or get_settings()

        try:
            content_length = request.headers.get("content-length")
            if content_length is not None:
                try:
                    byte_len = int(content_length)
                except ValueError:
                    return _build_error_response(
                        error_code="INVALID_CONTENT_LENGTH",
                        message="Malformed Content-Length header.",
                        status_code=400,
                    )
                if byte_len < 0 or byte_len > settings.max_request_body_bytes:
                    return _build_error_response(
                        error_code="PAYLOAD_TOO_LARGE",
                        message=(
                            f"Request body exceeds maximum allowed size of "
                            f"{settings.max_request_body_bytes} bytes."
                        ),
                        status_code=413,
                    )

            if not await self._check_rate_limit(request, settings):
                return _build_error_response(
                    error_code="RATE_LIMIT_EXCEEDED",
                    message="Too many requests. Please slow down and retry shortly.",
                    status_code=429,
                )

            response = await call_next(request)
            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
            get_runtime_metrics().record_http(
                status_code=response.status_code,
                duration_ms=duration_ms,
            )
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"

            logger.info(
                "HTTP request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        finally:
            request_id_ctx_var.reset(token)
