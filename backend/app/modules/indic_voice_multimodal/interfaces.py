from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.indic_voice_multimodal.schemas import (
    MultimodalStatusResponse,
    NormalizedUtterance,
    TextNormalizeRequest,
)


class IndicMultimodalProtocol(Protocol):
    """Typed boundary contract for Indic Voice & Multimodal Pipeline."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> MultimodalStatusResponse: ...

    def normalize_text(self, payload: TextNormalizeRequest) -> NormalizedUtterance: ...
