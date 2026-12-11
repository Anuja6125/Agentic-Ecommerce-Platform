from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.indic_voice_multimodal.providers import VisualAttributes

VoiceLifecycleState = Literal[
    "IDLE",
    "LISTENING",
    "TRANSCRIBING",
    "PROCESSING",
    "SPEAKING",
    "PERMISSION_DENIED",
    "TRANSCRIPTION_FAILED",
    "PROCESSING_FAILED",
    "SPEECH_GENERATION_FAILED",
    "CANCELLED",
]


class VoiceLanguageInfo(BaseModel):
    code: str
    locale: str
    name: str
    native_name: str
    script: str
    asr_supported: bool
    tts_supported: bool
    bhashini_code: str
    sarvam_code: str


class VoiceProvidersResponse(BaseModel):
    configured_asr_provider: str
    active_asr_provider: str
    asr_simulated: bool
    configured_tts_provider: str
    active_tts_provider: str
    tts_simulated: bool
    configured_vision_provider: str
    active_vision_provider: str
    vision_simulated: bool
    supported_audio_formats: list[str]
    supported_image_formats: list[str]
    max_audio_bytes: int
    max_audio_duration_seconds: float
    max_image_bytes: int
    max_image_dimension_px: int
    media_retention_seconds: int
    available_providers: dict[str, dict[str, bool]]


class VoiceConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    granted: bool
    source_channel: str = Field(default="web", max_length=32)


class VoiceConsentResponse(BaseModel):
    user_id: uuid.UUID
    consent_type: str = "VOICE_PROCESSING"
    granted: bool
    updated_at: datetime


class VoiceTranscribeJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: uuid.UUID | None = None
    audio_base64: str = Field(..., min_length=8)
    mime_type: str = Field(default="audio/wav", max_length=64)
    language: str | None = Field(default=None, max_length=16)
    duration_seconds: float | None = Field(default=None, gt=0)
    demo_utterance: str | None = Field(default=None, max_length=1000)
    simulate_provider_failure: bool = False


class VoiceTranscribeResponse(BaseModel):
    transcript: str
    normalized_text: str
    detected_language: str
    detected_locale: str
    detected_script: str
    is_code_mixed: bool
    preserved_entities: list[str]
    confidence: float
    provider: str
    fallback_used: bool = False
    simulated: bool
    disclaimer: str | None = None
    audio_duration_seconds: float
    asr_latency_ms: int
    media_record_id: uuid.UUID | None = None
    retention_status: str = "EPHEMERAL_DISCARDED"


class VoiceSynthesizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: uuid.UUID | None = None
    text: str = Field(..., min_length=1, max_length=2000)
    language: str = Field(default="en", max_length=16)
    voice_id: str | None = Field(default=None, max_length=64)
    simulate_provider_failure: bool = False


class VoiceSynthesizeResponse(BaseModel):
    audio_base64: str | None = None
    mime_type: str | None = None
    voice_id: str | None = None
    language: str
    duration_seconds: float = 0.0
    provider: str
    fallback_to_text_only: bool = False
    simulated: bool
    first_byte_latency_ms: int
    disclaimer: str | None = None
    error_message: str | None = None


class VoiceTurnJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: uuid.UUID
    audio_base64: str | None = None
    mime_type: str = Field(default="audio/wav", max_length=64)
    duration_seconds: float | None = Field(default=None, gt=0)
    language: str = Field(default="en", max_length=16)
    voice_id: str | None = Field(default=None, max_length=64)
    demo_utterance: str | None = Field(default=None, max_length=1000)
    require_tts: bool = True
    simulate_asr_failure: bool = False
    simulate_tts_failure: bool = False


class VoiceTurnResponse(BaseModel):
    session_id: uuid.UUID
    state: VoiceLifecycleState
    selected_language: str
    detected_language: str
    original_transcript: str
    normalized_query: str
    is_code_mixed: bool
    asr_provider: str
    asr_simulated: bool
    tts_provider: str
    tts_simulated: bool
    text_only_fallback: bool
    audio_base64: str | None = None
    audio_mime_type: str | None = None
    chat_response: dict[str, Any]
    timings_ms: dict[str, int]
    consent_verified: bool
    disclaimer: str | None = None


class VoiceInterruptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    reason: str = Field(default="barge_in_user_speaking", max_length=200)


class VoiceInterruptResponse(BaseModel):
    session_id: uuid.UUID
    previous_state: str
    state: VoiceLifecycleState
    interrupted: bool
    reason: str


class VisualSearchJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    session_id: uuid.UUID | None = None
    image_base64: str = Field(..., min_length=16)
    mime_type: str = Field(default="image/png", max_length=64)
    filename: str | None = Field(default=None, max_length=200)
    user_hint: str | None = Field(default=None, max_length=500)
    max_price: float | None = Field(default=None, ge=0)
    limit: int = Field(default=5, ge=1, le=20)
    simulate_provider_failure: bool = False


class VisualSearchProductMatch(BaseModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID
    merchant_id: uuid.UUID
    merchant_name: str
    name: str
    brand: str
    category: str
    sku: str
    variant_name: str
    selling_price: str
    mrp: str
    currency: str = "INR"
    in_stock: bool
    available_quantity: int
    average_rating: str
    image_url: str | None = None
    match_confidence: float
    match_explanation: str
    add_to_cart_payload: dict[str, Any]


class VisualSearchResponse(BaseModel):
    media_record_id: uuid.UUID
    exif_stripped: bool
    width_px: int
    height_px: int
    provider: str
    simulated: bool
    similarity_notice: str
    extracted_attributes: VisualAttributes
    total_matches: int
    products: list[VisualSearchProductMatch]
    timings_ms: dict[str, int]
    retention_status: str
    retention_expires_at: datetime


class MediaRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    session_id: uuid.UUID | None = None
    media_type: str
    mime_type: str
    byte_size: int
    duration_seconds: float | None = None
    width_px: int | None = None
    height_px: int | None = None
    exif_stripped: bool
    raw_persisted: bool
    consent_verified: bool
    provider_used: str
    simulated: bool
    retention_status: str
    retention_expires_at: datetime
    deleted_at: datetime | None = None
    created_at: datetime


class VoiceMetricsResponse(BaseModel):
    samples: dict[str, int]
    percentiles_ms: dict[str, dict[str, float]]
    provider_errors: int
    fallback_count: int
    language_counts: dict[str, int]
    rfp_target_ms: int = 500
    measurement_disclaimer: str = (
        "Measured across local/configured adapters; mocked local provider latencies "
        "do not prove production neural ASR/TTS SLA compliance."
    )
