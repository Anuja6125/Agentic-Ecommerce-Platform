from __future__ import annotations

import base64
import io
import json
import math
import struct
import time
import wave
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings, get_settings
from app.modules.indic_voice_multimodal.indic_nlp import (
    LANG_BY_CODE,
    detect_indic_language,
    normalize_language_code,
)


class ProviderExecutionError(Exception):
    """Raised when an external ASR, TTS, or Vision provider fails or times out."""

    def __init__(self, message: str, *, provider: str, timed_out: bool = False) -> None:
        super().__init__(message)
        self.provider = provider
        self.timed_out = timed_out


@dataclass(frozen=True)
class TranscriptionResult:
    transcript: str
    detected_language: str
    detected_locale: str
    confidence: float
    provider: str
    simulated: bool
    latency_ms: int
    disclaimer: str | None = None


@dataclass(frozen=True)
class SynthesisResult:
    audio_base64: str
    mime_type: str
    voice_id: str
    language: str
    duration_seconds: float
    provider: str
    simulated: bool
    first_byte_latency_ms: int
    disclaimer: str | None = None


class VisualAttributes(BaseModel):
    """Strict Pydantic schema for extracted product visual attributes (no PII/face fields)."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(..., min_length=1, max_length=100)
    brand: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, max_length=64)
    pattern: str | None = Field(default=None, max_length=64)
    material: str | None = Field(default=None, max_length=64)
    silhouette: str | None = Field(default=None, max_length=64)
    style: str | None = Field(default=None, max_length=64)
    visible_identifiers: list[str] = Field(default_factory=list, max_length=5)
    specifications: dict[str, str] = Field(default_factory=dict)
    search_query: str = Field(..., min_length=1, max_length=250)
    confidence: float = Field(default=0.78, ge=0.0, le=1.0)


@dataclass(frozen=True)
class VisionExtractionResult:
    attributes: VisualAttributes
    provider: str
    simulated: bool
    latency_ms: int
    disclaimer: str


# ---------------------------------------------------------------------------
# Provider Protocols
# ---------------------------------------------------------------------------


class SpeechToTextProvider(Protocol):
    name: str
    is_live: bool

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str,
        language: str | None = None,
        demo_utterance: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> TranscriptionResult: ...


class TextToSpeechProvider(Protocol):
    name: str
    is_live: bool

    async def synthesize(
        self,
        text: str,
        *,
        language: str = "en",
        voice_id: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> SynthesisResult: ...


class ImageUnderstandingProvider(Protocol):
    name: str
    is_live: bool

    async def extract_attributes(
        self,
        image_bytes: bytes,
        *,
        mime_type: str,
        filename: str | None = None,
        user_hint: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> VisionExtractionResult: ...


# ---------------------------------------------------------------------------
# Speech-to-Text (ASR) Implementations
# ---------------------------------------------------------------------------


class SarvamASRAdapter:
    """Sarvam AI Saarika ASR adapter (active only when SARVAM_API_KEY is configured)."""

    name = "sarvam"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def is_live(self) -> bool:
        return bool(self._settings.sarvam_api_key)

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str,
        language: str | None = None,
        demo_utterance: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> TranscriptionResult:
        if not self.is_live:
            raise ProviderExecutionError(
                "Sarvam ASR API key is not configured.", provider=self.name
            )
        started = time.perf_counter()
        lang_code = normalize_language_code(language)
        sarvam_lang = str(LANG_BY_CODE[lang_code]["sarvam_code"])
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    f"{self._settings.sarvam_api_base.rstrip('/')}/speech-to-text",
                    headers={"api-subscription-key": self._settings.sarvam_api_key},
                    data={"language_code": sarvam_lang, "model": "saarika:v2"},
                    files={"file": ("audio.wav", audio_bytes, mime_type)},
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderExecutionError(
                f"Sarvam ASR timed out: {exc or type(exc).__name__}",
                provider=self.name,
                timed_out=True,
            ) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"Sarvam ASR request failed: {exc or type(exc).__name__}",
                provider=self.name,
            ) from exc

        transcript = str(body.get("transcript") or "").strip()
        det_lang, _, _ = detect_indic_language(transcript, hint_language=language)
        return TranscriptionResult(
            transcript=transcript,
            detected_language=det_lang,
            detected_locale=str(LANG_BY_CODE[det_lang]["locale"]),
            confidence=float(body.get("confidence", 0.92)),
            provider=self.name,
            simulated=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class BhashiniASRAdapter:
    """Bhashini ULCA Indic ASR adapter (active only when BHASHINI credentials are configured)."""

    name = "bhashini"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def is_live(self) -> bool:
        return bool(self._settings.bhashini_api_key and self._settings.bhashini_user_id)

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str,
        language: str | None = None,
        demo_utterance: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> TranscriptionResult:
        if not self.is_live:
            raise ProviderExecutionError(
                "Bhashini ASR credentials are not configured.", provider=self.name
            )
        started = time.perf_counter()
        lang_code = normalize_language_code(language)
        bhashini_lang = str(LANG_BY_CODE[lang_code]["bhashini_code"])
        payload = {
            "pipelineTasks": [
                {
                    "taskType": "asr",
                    "config": {"language": {"sourceLanguage": bhashini_lang}},
                }
            ],
            "inputData": {
                "audio": [{"audioContent": base64.b64encode(audio_bytes).decode("ascii")}]
            },
        }
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    f"{self._settings.bhashini_api_base.rstrip('/')}/services/inference/pipeline",
                    headers={
                        "Authorization": self._settings.bhashini_api_key,
                        "userID": self._settings.bhashini_user_id,
                    },
                    json=payload,
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderExecutionError(
                f"Bhashini ASR timed out: {exc or type(exc).__name__}",
                provider=self.name,
                timed_out=True,
            ) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"Bhashini ASR failed: {exc or type(exc).__name__}",
                provider=self.name,
            ) from exc

        outputs = body.get("pipelineResponse") or [{}]
        transcript = str(((outputs[0].get("output") or [{}])[0]).get("source") or "").strip()
        det_lang, _, _ = detect_indic_language(transcript, hint_language=language)
        return TranscriptionResult(
            transcript=transcript,
            detected_language=det_lang,
            detected_locale=str(LANG_BY_CODE[det_lang]["locale"]),
            confidence=0.90,
            provider=self.name,
            simulated=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class LocalDemoASRAdapter:
    """Explicitly simulated local ASR adapter; never pretends to run live speech recognition."""

    name = "local_demo"
    is_live = False

    _DEFAULT_DEMO_BY_LANG = {
        "hi": "मुझे 2500 के नीचे रनिंग शूज चाहिए साइज 9",
        "hinglish": "Mujhe 2500 ke neeche running shoes chahiye size 9",
        "mr": "मला 2500 रुपयांपर्यंत रनिंग शूज दाखवा साइज 9",
        "ta": "2500 கீழ் ரன்னிங் ஷூ காட்டு size 9",
        "te": "2500 లోపు రన్నింగ్ షూస్ చూపించు size 9",
        "bn": "2500 এর নিচে রানিং শুজ দেখাও size 9",
        "gu": "2500 ની નીચે રનિંગ શૂઝ બતાવો size 9",
        "kn": "2500 ಒಳಗೆ ರನ್ನಿಂಗ್ ಶೂಸ್ ತೋರಿಸಿ size 9",
        "en": "I need running shoes under 2500 size 9",
    }

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str,
        language: str | None = None,
        demo_utterance: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> TranscriptionResult:
        _ = (audio_bytes, mime_type, timeout_seconds)
        started = time.perf_counter()
        lang_hint = normalize_language_code(language)
        transcript = (
            demo_utterance.strip()
            if demo_utterance and demo_utterance.strip()
            else self._DEFAULT_DEMO_BY_LANG.get(lang_hint, self._DEFAULT_DEMO_BY_LANG["en"])
        )
        det_lang, _, _ = detect_indic_language(transcript, hint_language=lang_hint)
        return TranscriptionResult(
            transcript=transcript,
            detected_language=det_lang,
            detected_locale=str(LANG_BY_CODE[det_lang]["locale"]),
            confidence=0.85,
            provider=self.name,
            simulated=True,
            latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
            disclaimer=(
                "Simulated local ASR transcript (no live Sarvam/Bhashini ASR key configured)."
            ),
        )


# ---------------------------------------------------------------------------
# Text-to-Speech (TTS) Implementations
# ---------------------------------------------------------------------------


def _generate_simulated_wav_bytes(duration_seconds: float = 0.35, freq_hz: float = 520.0) -> bytes:
    """Generate a tiny valid 8kHz mono PCM WAV tone so browser audio controls work cleanly."""
    sample_rate = 8000
    n_frames = max(400, min(int(sample_rate * duration_seconds), sample_rate * 2))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            # Gentle fade-in/out chime
            env = min(1.0, i / 200.0, (n_frames - i) / 200.0)
            sample = int(3200 * env * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class SarvamTTSAdapter:
    """Sarvam AI Bulbul TTS adapter (active only when SARVAM_API_KEY is configured)."""

    name = "sarvam"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def is_live(self) -> bool:
        return bool(self._settings.sarvam_api_key)

    async def synthesize(
        self,
        text: str,
        *,
        language: str = "en",
        voice_id: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> SynthesisResult:
        if not self.is_live:
            raise ProviderExecutionError("Sarvam TTS API key not configured.", provider=self.name)
        started = time.perf_counter()
        lang_code = normalize_language_code(language)
        sarvam_lang = str(LANG_BY_CODE[lang_code]["sarvam_code"])
        speaker = voice_id or "meera"
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    f"{self._settings.sarvam_api_base.rstrip('/')}/text-to-speech",
                    headers={"api-subscription-key": self._settings.sarvam_api_key},
                    json={
                        "inputs": [text[:500]],
                        "target_language_code": sarvam_lang,
                        "speaker": speaker,
                        "model": "bulbul:v1",
                    },
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderExecutionError(
                f"Sarvam TTS timed out: {exc or type(exc).__name__}",
                provider=self.name,
                timed_out=True,
            ) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"Sarvam TTS failed: {exc or type(exc).__name__}", provider=self.name
            ) from exc

        audios = body.get("audios") or [""]
        return SynthesisResult(
            audio_base64=str(audios[0]),
            mime_type="audio/wav",
            voice_id=speaker,
            language=lang_code,
            duration_seconds=round(max(1.0, len(text) / 16.0), 2),
            provider=self.name,
            simulated=False,
            first_byte_latency_ms=int((time.perf_counter() - started) * 1000),
        )


class BhashiniTTSAdapter:
    """Bhashini Indic TTS adapter (active only when BHASHINI credentials are configured)."""

    name = "bhashini"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def is_live(self) -> bool:
        return bool(self._settings.bhashini_api_key and self._settings.bhashini_user_id)

    async def synthesize(
        self,
        text: str,
        *,
        language: str = "en",
        voice_id: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> SynthesisResult:
        if not self.is_live:
            raise ProviderExecutionError(
                "Bhashini TTS credentials not configured.", provider=self.name
            )
        started = time.perf_counter()
        lang_code = normalize_language_code(language)
        bhashini_lang = str(LANG_BY_CODE[lang_code]["bhashini_code"])
        gender = "male" if (voice_id or "").lower() == "male" else "female"
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(
                    f"{self._settings.bhashini_api_base.rstrip('/')}/services/inference/pipeline",
                    headers={
                        "Authorization": self._settings.bhashini_api_key,
                        "userID": self._settings.bhashini_user_id,
                    },
                    json={
                        "pipelineTasks": [
                            {
                                "taskType": "tts",
                                "config": {
                                    "language": {"sourceLanguage": bhashini_lang},
                                    "gender": gender,
                                },
                            }
                        ],
                        "inputData": {"input": [{"source": text[:500]}]},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderExecutionError(
                f"Bhashini TTS timed out: {exc or type(exc).__name__}",
                provider=self.name,
                timed_out=True,
            ) from exc
        except Exception as exc:
            raise ProviderExecutionError(
                f"Bhashini TTS failed: {exc or type(exc).__name__}", provider=self.name
            ) from exc

        outputs = body.get("pipelineResponse") or [{}]
        audio_b64 = str(((outputs[0].get("audio") or [{}])[0]).get("audioContent") or "")
        return SynthesisResult(
            audio_base64=audio_b64,
            mime_type="audio/wav",
            voice_id=gender,
            language=lang_code,
            duration_seconds=round(max(1.0, len(text) / 16.0), 2),
            provider=self.name,
            simulated=False,
            first_byte_latency_ms=int((time.perf_counter() - started) * 1000),
        )


class LocalDemoTTSAdapter:
    """Explicitly simulated local WAV TTS adapter (never claims real neural voice synthesis)."""

    name = "local_demo"
    is_live = False

    async def synthesize(
        self,
        text: str,
        *,
        language: str = "en",
        voice_id: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> SynthesisResult:
        _ = timeout_seconds
        started = time.perf_counter()
        lang_code = normalize_language_code(language)
        wav_bytes = _generate_simulated_wav_bytes(duration_seconds=0.30)
        return SynthesisResult(
            audio_base64=base64.b64encode(wav_bytes).decode("ascii"),
            mime_type="audio/wav",
            voice_id=voice_id or f"sim-{lang_code}-voice",
            language=lang_code,
            duration_seconds=0.30,
            provider=self.name,
            simulated=True,
            first_byte_latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
            disclaimer=(
                "Simulated local WAV audio tone (no live Sarvam/Bhashini TTS configured); "
                "use browser speech or text transcript for spoken playback."
            ),
        )


# ---------------------------------------------------------------------------
# Vision / Image Understanding Implementations
# ---------------------------------------------------------------------------


class LiteLLMVisionAdapter:
    """Configurable vision-capable LLM adapter via LiteLLM (active when vision_model configured)."""

    name = "litellm_vision"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def is_live(self) -> bool:
        return bool(self._settings.vision_model and self._settings.configured_llm_providers)

    async def extract_attributes(
        self,
        image_bytes: bytes,
        *,
        mime_type: str,
        filename: str | None = None,
        user_hint: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> VisionExtractionResult:
        if not self.is_live:
            raise ProviderExecutionError(
                "Vision LLM model or API key is not configured.", provider=self.name
            )
        import litellm

        started = time.perf_counter()
        b64 = base64.b64encode(image_bytes).decode("ascii")
        prompt = (
            "Extract product shopping attributes ONLY (ignore faces/people/PII) as strict JSON: "
            "{category, brand, color, pattern, material, silhouette, style, visible_identifiers, "
            "specifications, search_query, confidence}."
        )
        if user_hint:
            prompt += f" Shopper note: {user_hint}"
        try:
            resp = await litellm.acompletion(
                model=self._settings.vision_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                            },
                        ],
                    }
                ],
                timeout=timeout_seconds,
                response_format={"type": "json_object"},
            )
            content = resp.choices[0].message.content or "{}"
            attrs = VisualAttributes.model_validate(json.loads(content))
        except Exception as exc:
            raise ProviderExecutionError(
                f"LiteLLM vision extraction failed: {exc or type(exc).__name__}",
                provider=self.name,
            ) from exc

        return VisionExtractionResult(
            attributes=attrs,
            provider=self.name,
            simulated=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            disclaimer=(
                "Visual search returns catalog similarity matches based on extracted attributes, "
                "not guaranteed identical SKU matches."
            ),
        )


class LocalDemoVisionAdapter:
    """Deterministic local visual attribute extractor (explicitly simulated)."""

    name = "local_demo"
    is_live = False

    _KEYWORD_PROFILES: list[tuple[tuple[str, ...], dict[str, Any]]] = [
        (
            (
                "shoe",
                "sneaker",
                "runner",
                "running",
                "footwear",
                "nike",
                "puma",
                "campus",
                "adidas",
            ),
            {
                "category": "Footwear",
                "material": "Breathable Mesh",
                "silhouette": "Low-top athletic runner",
                "style": "Sporty / Running",
                "search_query": "running shoes",
            },
        ),
        (
            ("kurta", "shirt", "jeans", "dress", "fashion", "apparel", "fabindia", "biba"),
            {
                "category": "Fashion",
                "material": "Cotton Blend",
                "silhouette": "Regular Fit",
                "style": "Casual / Ethnic",
                "search_query": "cotton kurta shirt",
            },
        ),
        (
            (
                "headphone",
                "earbud",
                "audio",
                "watch",
                "charger",
                "mouse",
                "sony",
                "boat",
                "oneplus",
            ),
            {
                "category": "Electronics",
                "material": "Matte Polymer & Aluminum",
                "silhouette": "Compact Wireless",
                "style": "Modern Tech",
                "search_query": "wireless headphones earbuds",
            },
        ),
        (
            ("cooker", "flask", "bottle", "fryer", "fan", "kitchen", "prestige", "milton"),
            {
                "category": "Home & Kitchen",
                "material": "Stainless Steel",
                "silhouette": "Countertop Appliance",
                "style": "Utility Home",
                "search_query": "stainless steel kitchen flask cooker",
            },
        ),
        (
            ("serum", "sunscreen", "cream", "cleanser", "skincare", "beauty", "minimalist"),
            {
                "category": "Personal Care",
                "material": "Dropper / Tube Packaging",
                "silhouette": "Skincare Bottle",
                "style": "Dermatological",
                "search_query": "sunscreen serum skincare",
            },
        ),
    ]

    _COLORS = ("black", "white", "blue", "red", "grey", "green", "navy", "silver", "beige", "pink")
    _BRANDS = (
        "Nike",
        "Puma",
        "Adidas",
        "Campus",
        "Skechers",
        "Sony",
        "boAt",
        "OnePlus",
        "Prestige",
        "Milton",
        "Fabindia",
        "Minimalist",
    )

    async def extract_attributes(
        self,
        image_bytes: bytes,
        *,
        mime_type: str,
        filename: str | None = None,
        user_hint: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> VisionExtractionResult:
        _ = (mime_type, timeout_seconds)
        started = time.perf_counter()
        cue_text = f"{filename or ''} {user_hint or ''}".lower()

        profile = self._KEYWORD_PROFILES[0][1]  # Default to footwear reference
        for keywords, prof in self._KEYWORD_PROFILES:
            if any(k in cue_text for k in keywords):
                profile = prof
                break

        detected_brand = next((b for b in self._BRANDS if b.lower() in cue_text), None)
        detected_color = next((c.title() for c in self._COLORS if c in cue_text), "Black")

        query_parts: list[str] = []
        if detected_brand:
            query_parts.append(detected_brand)
        query_parts.append(profile["search_query"])

        attrs = VisualAttributes(
            category=profile["category"],
            brand=detected_brand,
            color=detected_color,
            pattern="Solid",
            material=profile["material"],
            silhouette=profile["silhouette"],
            style=profile["style"],
            visible_identifiers=[detected_brand] if detected_brand else [],
            specifications={
                "image_bytes_analyzed": str(len(image_bytes)),
                "pii_face_recognition": "disabled",
            },
            search_query=" ".join(query_parts),
            confidence=0.76,
        )
        return VisionExtractionResult(
            attributes=attrs,
            provider=self.name,
            simulated=True,
            latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
            disclaimer=(
                "Simulated local vision extractor active (no live vision LLM configured). "
                "Returned products are catalog similarity matches, not exact visual matches."
            ),
        )
