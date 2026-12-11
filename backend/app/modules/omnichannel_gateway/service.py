from __future__ import annotations

import json
import uuid

from app.core.errors import NotFoundError, ServiceUnavailableError
from app.core.redis import RedisManager
from app.core.schemas import ModuleDescriptor
from app.modules.omnichannel_gateway.schemas import (
    GatewayStatusResponse,
    SessionCreateRequest,
    SessionEnvelope,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="omnichannel_gateway",
    name="Omnichannel Gateway & Session",
    number=1,
    api_prefix="/api/v1/gateway",
    database_schema="gateway",
    stage="foundation",
    responsibility=(
        "Terminates Web, WhatsApp, and Voice channels, enforces session lifecycle, "
        "and manages Redis-backed conversational session envelopes."
    ),
    extraction_target="gateway-edge-service",
)


class OmnichannelGatewayService:
    """Isolated domain service for channel ingress and Redis session state."""

    DEFAULT_TTL_SECONDS = 3600

    def __init__(self, redis_manager: RedisManager) -> None:
        self._redis = redis_manager

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> GatewayStatusResponse:
        return GatewayStatusResponse(
            module=MODULE_DESCRIPTOR,
            supported_channels=["web", "mobile_web", "whatsapp", "voice"],
            default_ttl_seconds=self.DEFAULT_TTL_SECONDS,
        )

    async def create_session(self, payload: SessionCreateRequest) -> SessionEnvelope:
        session_id = f"sess_{uuid.uuid4().hex[:16]}"
        envelope = SessionEnvelope(
            session_id=session_id,
            channel=payload.channel,
            locale=payload.locale,
            user_ref=payload.user_ref,
            persisted_in_redis=True,
            ttl_seconds=self.DEFAULT_TTL_SECONDS,
        )
        redis_key = self._redis.namespaced_key("gateway_session", session_id)
        try:
            await self._redis.client.set(
                redis_key,
                envelope.model_dump_json(),
                ex=self.DEFAULT_TTL_SECONDS,
            )
        except Exception as exc:
            raise ServiceUnavailableError(
                "Session store (Redis) is currently unavailable.",
                details={"dependency": "redis", "reason": str(exc)},
            ) from exc
        return envelope

    async def get_session(self, session_id: str) -> SessionEnvelope:
        redis_key = self._redis.namespaced_key("gateway_session", session_id)
        try:
            raw = await self._redis.client.get(redis_key)
        except Exception as exc:
            raise ServiceUnavailableError(
                "Session store (Redis) is currently unavailable.",
                details={"dependency": "redis", "reason": str(exc)},
            ) from exc
        if raw is None:
            raise NotFoundError(
                f"Session '{session_id}' was not found or has expired.",
                details={"session_id": session_id},
            )
        return SessionEnvelope.model_validate(json.loads(raw))
