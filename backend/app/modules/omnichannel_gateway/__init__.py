"""Module 1: Omnichannel Gateway & Session."""

from app.modules.omnichannel_gateway.interfaces import OmnichannelGatewayProtocol
from app.modules.omnichannel_gateway.router import router
from app.modules.omnichannel_gateway.service import MODULE_DESCRIPTOR, OmnichannelGatewayService

__all__ = [
    "MODULE_DESCRIPTOR",
    "OmnichannelGatewayProtocol",
    "OmnichannelGatewayService",
    "router",
]
