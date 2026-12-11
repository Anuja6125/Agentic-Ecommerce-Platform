"""Module 2: Indic Voice & Multimodal Pipeline."""

from app.modules.indic_voice_multimodal.interfaces import IndicMultimodalProtocol
from app.modules.indic_voice_multimodal.router import router
from app.modules.indic_voice_multimodal.service import MODULE_DESCRIPTOR, IndicMultimodalService

__all__ = [
    "IndicMultimodalProtocol",
    "IndicMultimodalService",
    "MODULE_DESCRIPTOR",
    "router",
]
