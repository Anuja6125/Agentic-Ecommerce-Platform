from __future__ import annotations

import re

from app.core.schemas import ModuleDescriptor
from app.modules.indic_voice_multimodal.schemas import (
    MultimodalStatusResponse,
    NormalizedUtterance,
    TextNormalizeRequest,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="indic_voice_multimodal",
    name="Indic Voice & Multimodal Pipeline",
    number=2,
    api_prefix="/api/v1/multimodal",
    database_schema=None,
    stage="foundation",
    responsibility=(
        "Handles Indic script detection, Hinglish/code-mixed normalization, and future "
        "ASR/TTS and visual product query preprocessing."
    ),
    extraction_target="indic-multimodal-service",
)


class IndicMultimodalService:
    """Stateless text normalization and multimodal preprocessing boundary."""

    SUPPORTED_LOCALES = [
        "en-IN",
        "hi-IN",
        "ta-IN",
        "te-IN",
        "bn-IN",
        "mr-IN",
        "kn-IN",
    ]

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> MultimodalStatusResponse:
        return MultimodalStatusResponse(
            module=MODULE_DESCRIPTOR,
            supported_locales=self.SUPPORTED_LOCALES,
            modalities=["text", "voice_asr", "voice_tts", "image"],
        )

    def normalize_text(self, payload: TextNormalizeRequest) -> NormalizedUtterance:
        cleaned = re.sub(r"\s+", " ", payload.text).strip()
        has_devanagari = any("\u0900" <= ch <= "\u097f" for ch in cleaned)
        has_tamil = any("\u0b80" <= ch <= "\u0bff" for ch in cleaned)
        has_latin = any("a" <= ch.lower() <= "z" for ch in cleaned)

        if has_devanagari and has_latin:
            script = "mixed"
            locale = payload.hint_locale or "hi-IN"
        elif has_devanagari:
            script = "devanagari"
            locale = payload.hint_locale or "hi-IN"
        elif has_tamil:
            script = "tamil"
            locale = payload.hint_locale or "ta-IN"
        elif has_latin:
            script = "latin"
            locale = payload.hint_locale or "en-IN"
        else:
            script = "other"
            locale = payload.hint_locale or "en-IN"

        return NormalizedUtterance(
            normalized_text=cleaned,
            detected_script=script,
            inferred_locale=locale,
        )
