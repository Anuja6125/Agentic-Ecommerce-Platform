from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.omnichannel_gateway.schemas import (
    GatewayStatusResponse,
    SessionCreateRequest,
    SessionEnvelope,
)


class OmnichannelGatewayProtocol(Protocol):
    """Typed boundary contract for Omnichannel Gateway & Session."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> GatewayStatusResponse: ...

    async def create_session(self, payload: SessionCreateRequest) -> SessionEnvelope: ...

    async def get_session(self, session_id: str) -> SessionEnvelope: ...
