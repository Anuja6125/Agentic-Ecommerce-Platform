from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor


class TextNormalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1, max_length=2000)
    hint_locale: str | None = Field(default=None, pattern=r"^[a-z]{2}-[A-Z]{2}$")


class NormalizedUtterance(BaseModel):
    normalized_text: str
    detected_script: Literal["latin", "devanagari", "tamil", "mixed", "other"]
    inferred_locale: str
    asr_provider_status: Literal["unconfigured"] = "unconfigured"


class MultimodalStatusResponse(BaseModel):
    module: ModuleDescriptor
    supported_locales: list[str]
    modalities: list[Literal["text", "voice_asr", "voice_tts", "image"]]
    voice_pipeline_status: Literal["unconfigured"] = "unconfigured"
