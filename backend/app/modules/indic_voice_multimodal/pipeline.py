from __future__ import annotations

import base64
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.base import utc_now
from app.domains.agents.models import ConversationSession
from app.domains.operations.models import AuditLog
from app.domains.users.models import User, UserConsent
from app.domains.voice_multimodal.models import MultimodalMediaRecord, VoiceSessionMetadata
from app.modules.hybrid_catalog_search.search_engine import HybridSearchEngine
from app.modules.indic_voice_multimodal.indic_nlp import (
    LANG_BY_CODE,
    SUPPORTED_INDIC_LANGUAGES,
    format_response_for_language,
    normalize_indic_utterance,
    normalize_language_code,
)
from app.modules.indic_voice_multimodal.media_security import (
    SUPPORTED_AUDIO_MIMES,
    SUPPORTED_IMAGE_MIMES,
    validate_and_sanitize_image,
    validate_audio_upload,
)
from app.modules.indic_voice_multimodal.providers import (
    BhashiniASRAdapter,
    BhashiniTTSAdapter,
    ImageUnderstandingProvider,
    LiteLLMVisionAdapter,
    LocalDemoASRAdapter,
    LocalDemoTTSAdapter,
    LocalDemoVisionAdapter,
    ProviderExecutionError,
    SarvamASRAdapter,
    SarvamTTSAdapter,
    SpeechToTextProvider,
    TextToSpeechProvider,
)
from app.modules.indic_voice_multimodal.voice_schemas import (
    MediaRecordRead,
    VisualSearchProductMatch,
    VisualSearchResponse,
    VoiceConsentRequest,
    VoiceConsentResponse,
    VoiceInterruptResponse,
    VoiceLanguageInfo,
    VoiceMetricsResponse,
    VoiceProvidersResponse,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
    VoiceTranscribeResponse,
    VoiceTurnResponse,
)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


class VoiceMultimodalMetrics:
    """Rolling latency and error metrics collector for voice & multimodal discovery."""

    def __init__(self, window_size: int = 500) -> None:
        self._series: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=window_size))
        self.provider_errors: int = 0
        self.fallback_count: int = 0
        self.language_counts: dict[str, int] = defaultdict(int)

    def observe(self, metric_name: str, value_ms: float) -> None:
        self._series[metric_name].append(float(value_ms))

    def record_language(self, lang_code: str) -> None:
        self.language_counts[lang_code] += 1

    def record_error(self, *, fallback_used: bool = False) -> None:
        self.provider_errors += 1
        if fallback_used:
            self.fallback_count += 1

    def snapshot(self) -> VoiceMetricsResponse:
        metric_names = (
            "audio_upload",
            "asr",
            "language_detection",
            "llm_processing",
            "tts_first_byte",
            "end_to_end_turnaround",
            "image_processing",
            "visual_search",
        )
        samples: dict[str, int] = {}
        percentiles: dict[str, dict[str, float]] = {}
        for name in metric_names:
            vals = list(self._series.get(name, []))
            samples[name] = len(vals)
            percentiles[name] = {
                "p50": _percentile(vals, 50),
                "p95": _percentile(vals, 95),
                "p99": _percentile(vals, 99),
            }
        return VoiceMetricsResponse(
            samples=samples,
            percentiles_ms=percentiles,
            provider_errors=self.provider_errors,
            fallback_count=self.fallback_count,
            language_counts=dict(self.language_counts),
        )


class VoiceMultimodalPipelineService:
    """Unified Indic Voice (ASR/TTS/NLP) & Visual Product Discovery orchestrator."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        hybrid_search_engine: HybridSearchEngine | None = None,
        asr_provider: SpeechToTextProvider | None = None,
        tts_provider: TextToSpeechProvider | None = None,
        vision_provider: ImageUnderstandingProvider | None = None,
        metrics: VoiceMultimodalMetrics | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._hybrid_search = hybrid_search_engine
        self._metrics = metrics or VoiceMultimodalMetrics()
        self._rate_hits: dict[str, deque[float]] = defaultdict(deque)

        self._demo_asr = LocalDemoASRAdapter()
        self._demo_tts = LocalDemoTTSAdapter()
        self._demo_vision = LocalDemoVisionAdapter()

        self._asr_adapters: dict[str, SpeechToTextProvider] = {
            "sarvam": SarvamASRAdapter(self._settings),
            "bhashini": BhashiniASRAdapter(self._settings),
            "local_demo": self._demo_asr,
        }
        self._tts_adapters: dict[str, TextToSpeechProvider] = {
            "sarvam": SarvamTTSAdapter(self._settings),
            "bhashini": BhashiniTTSAdapter(self._settings),
            "local_demo": self._demo_tts,
        }
        self._vision_adapters: dict[str, ImageUnderstandingProvider] = {
            "litellm_vision": LiteLLMVisionAdapter(self._settings),
            "local_demo": self._demo_vision,
        }
        self._override_asr = asr_provider
        self._override_tts = tts_provider
        self._override_vision = vision_provider

    @property
    def metrics(self) -> VoiceMultimodalMetrics:
        return self._metrics

    def _select_asr(self) -> SpeechToTextProvider:
        if self._override_asr is not None:
            return self._override_asr
        pref = self._settings.asr_provider
        if pref != "auto" and pref in self._asr_adapters:
            cand = self._asr_adapters[pref]
            if cand.is_live or pref == "local_demo":
                return cand
        for key in ("sarvam", "bhashini"):
            if self._asr_adapters[key].is_live:
                return self._asr_adapters[key]
        return self._demo_asr

    def _select_tts(self) -> TextToSpeechProvider:
        if self._override_tts is not None:
            return self._override_tts
        pref = self._settings.tts_provider
        if pref != "auto" and pref in self._tts_adapters:
            cand = self._tts_adapters[pref]
            if cand.is_live or pref == "local_demo":
                return cand
        for key in ("sarvam", "bhashini"):
            if self._tts_adapters[key].is_live:
                return self._tts_adapters[key]
        return self._demo_tts

    def _select_vision(self) -> ImageUnderstandingProvider:
        if self._override_vision is not None:
            return self._override_vision
        pref = self._settings.vision_provider
        if pref == "litellm_vision" and self._vision_adapters["litellm_vision"].is_live:
            return self._vision_adapters["litellm_vision"]
        if pref == "auto" and self._vision_adapters["litellm_vision"].is_live:
            return self._vision_adapters["litellm_vision"]
        return self._demo_vision

    def get_providers_info(self) -> VoiceProvidersResponse:
        asr = self._select_asr()
        tts = self._select_tts()
        vis = self._select_vision()
        return VoiceProvidersResponse(
            configured_asr_provider=self._settings.asr_provider,
            active_asr_provider=asr.name,
            asr_simulated=not asr.is_live,
            configured_tts_provider=self._settings.tts_provider,
            active_tts_provider=tts.name,
            tts_simulated=not tts.is_live,
            configured_vision_provider=self._settings.vision_provider,
            active_vision_provider=vis.name,
            vision_simulated=not vis.is_live,
            supported_audio_formats=sorted(set(SUPPORTED_AUDIO_MIMES.keys())),
            supported_image_formats=sorted(set(SUPPORTED_IMAGE_MIMES.keys())),
            max_audio_bytes=self._settings.voice_max_audio_bytes,
            max_audio_duration_seconds=self._settings.voice_max_audio_duration_seconds,
            max_image_bytes=self._settings.image_max_bytes,
            max_image_dimension_px=self._settings.image_max_dimension_px,
            media_retention_seconds=self._settings.media_retention_seconds,
            available_providers={
                "asr": {k: v.is_live for k, v in self._asr_adapters.items()},
                "tts": {k: v.is_live for k, v in self._tts_adapters.items()},
                "vision": {k: v.is_live for k, v in self._vision_adapters.items()},
            },
        )

    def list_languages(self) -> list[VoiceLanguageInfo]:
        return [VoiceLanguageInfo(**lang) for lang in SUPPORTED_INDIC_LANGUAGES]

    def _enforce_rate_limit(self, user_id: uuid.UUID) -> None:
        now = time.monotonic()
        bucket = self._rate_hits[str(user_id)]
        cutoff = now - 60.0
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self._settings.voice_rate_limit_per_minute:
            raise AppError(
                "Voice/multimodal rate limit exceeded; please retry shortly.",
                error_code="VOICE_RATE_LIMIT_EXCEEDED",
                status_code=429,
            )
        bucket.append(now)

    async def _verify_user_and_session(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
    ) -> ConversationSession | None:
        user = (
            await session.execute(select(User).where(User.id == user_id, User.deleted_at.is_(None)))
        ).scalar_one_or_none()
        if user is None:
            raise AppError(
                f"User {user_id} not found.", error_code="USER_NOT_FOUND", status_code=404
            )

        if session_id is None:
            return None

        conv = (
            await session.execute(
                select(ConversationSession).where(ConversationSession.id == session_id)
            )
        ).scalar_one_or_none()
        if conv is not None and conv.user_id is not None and conv.user_id != user_id:
            raise AppError(
                "You are not authorized to access this voice conversation session.",
                error_code="VOICE_SESSION_OWNERSHIP_DENIED",
                status_code=403,
            )
        return conv

    async def _check_voice_consent(
        self, session: AsyncSession, user_id: uuid.UUID, *, enforce: bool = True
    ) -> UserConsent | None:
        consent = (
            await session.execute(
                select(UserConsent)
                .where(
                    UserConsent.user_id == user_id,
                    UserConsent.consent_type == "VOICE_PROCESSING",
                    UserConsent.granted.is_(True),
                    UserConsent.revoked_at.is_(None),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if enforce and consent is None:
            raise AppError(
                "Explicit VOICE_PROCESSING consent is required before microphone audio processing.",
                error_code="VOICE_CONSENT_REQUIRED",
                status_code=403,
            )
        return consent

    async def set_voice_consent(
        self, session: AsyncSession, req: VoiceConsentRequest
    ) -> VoiceConsentResponse:
        await self._verify_user_and_session(session, req.user_id, None)
        now = utc_now()
        consent = (
            await session.execute(
                select(UserConsent)
                .where(
                    UserConsent.user_id == req.user_id,
                    UserConsent.consent_type == "VOICE_PROCESSING",
                    UserConsent.consent_version == "v1.0",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if consent is None:
            consent = UserConsent(
                user_id=req.user_id,
                consent_type="VOICE_PROCESSING",
                consent_version="v1.0",
                granted=req.granted,
                granted_at=now if req.granted else None,
                revoked_at=None if req.granted else now,
                source_channel=req.source_channel,
            )
            session.add(consent)
        else:
            consent.granted = req.granted
            consent.granted_at = now if req.granted else consent.granted_at
            consent.revoked_at = None if req.granted else now

        session.add(
            AuditLog(
                actor_type="USER",
                actor_id=str(req.user_id),
                action="VOICE_CONSENT_GRANTED" if req.granted else "VOICE_CONSENT_REVOKED",
                resource_type="USER_CONSENT",
                resource_id=str(req.user_id),
                after_state={"consent_type": "VOICE_PROCESSING", "granted": req.granted},
            )
        )
        await session.commit()
        return VoiceConsentResponse(user_id=req.user_id, granted=req.granted, updated_at=now)

    async def _upsert_voice_session(
        self,
        session: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        state: str,
        selected_language: str,
        detected_language: str | None = None,
        asr_provider: str = "local_demo",
        tts_provider: str = "local_demo",
        consent_verified: bool = False,
        consent_ref: str | None = None,
        simulated: bool = True,
        turn_latency_ms: int | None = None,
        increment_turns: bool = False,
        metrics_patch: dict[str, Any] | None = None,
    ) -> VoiceSessionMetadata:
        meta = (
            await session.execute(
                select(VoiceSessionMetadata).where(VoiceSessionMetadata.session_id == session_id)
            )
        ).scalar_one_or_none()
        if meta is None:
            # Ensure ConversationSession exists
            conv = (
                await session.execute(
                    select(ConversationSession).where(ConversationSession.id == session_id)
                )
            ).scalar_one_or_none()
            if conv is None:
                conv = ConversationSession(
                    id=session_id,
                    session_token=f"voice-{session_id.hex}",
                    user_id=user_id,
                    channel="VOICE",
                    locale=str(LANG_BY_CODE[normalize_language_code(selected_language)]["locale"]),
                    status="ACTIVE",
                )
                session.add(conv)
                await session.flush()

            meta = VoiceSessionMetadata(
                session_id=session_id,
                user_id=user_id,
                state=state,
                selected_language=selected_language,
                detected_language=detected_language,
                asr_provider=asr_provider,
                tts_provider=tts_provider,
                consent_verified=consent_verified,
                consent_reference=consent_ref,
                simulated=simulated,
                total_turns=1 if increment_turns else 0,
                last_turn_latency_ms=turn_latency_ms,
                metrics_json=metrics_patch or {},
            )
            session.add(meta)
        else:
            meta.state = state
            meta.selected_language = selected_language
            if detected_language:
                meta.detected_language = detected_language
            meta.asr_provider = asr_provider
            meta.tts_provider = tts_provider
            meta.consent_verified = consent_verified or meta.consent_verified
            if consent_ref:
                meta.consent_reference = consent_ref
            meta.simulated = simulated
            if increment_turns:
                meta.total_turns += 1
            if turn_latency_ms is not None:
                meta.last_turn_latency_ms = turn_latency_ms
            if metrics_patch:
                merged = dict(meta.metrics_json or {})
                merged.update(metrics_patch)
                meta.metrics_json = merged
        await session.flush()
        return meta

    # ------------------------------------------------------------------
    # ASR Transcription
    # ------------------------------------------------------------------

    async def transcribe_audio(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        audio_bytes: bytes,
        mime_type: str,
        language: str | None = None,
        declared_duration: float | None = None,
        demo_utterance: str | None = None,
        simulate_provider_failure: bool = False,
        require_consent: bool = True,
    ) -> VoiceTranscribeResponse:
        self._enforce_rate_limit(user_id)
        await self._verify_user_and_session(session, user_id, session_id)
        consent = await self._check_voice_consent(session, user_id, enforce=require_consent)

        upload_started = time.perf_counter()
        validated = validate_audio_upload(
            audio_bytes,
            content_type=mime_type,
            declared_duration_seconds=declared_duration,
        )
        self._metrics.observe("audio_upload", (time.perf_counter() - upload_started) * 1000)

        provider = self._select_asr()
        fallback_used = False
        try:
            if simulate_provider_failure:
                raise ProviderExecutionError(
                    "Simulated primary ASR provider timeout.",
                    provider=provider.name,
                    timed_out=True,
                )
            asr_res = await provider.transcribe(
                validated.raw_bytes,
                mime_type=validated.mime_type,
                language=language,
                demo_utterance=demo_utterance,
                timeout_seconds=self._settings.voice_provider_timeout_seconds,
            )
        except ProviderExecutionError:
            self._metrics.record_error(fallback_used=True)
            fallback_used = True
            asr_res = await self._demo_asr.transcribe(
                validated.raw_bytes,
                mime_type=validated.mime_type,
                language=language,
                demo_utterance=demo_utterance,
                timeout_seconds=self._settings.voice_provider_timeout_seconds,
            )

        self._metrics.observe("asr", asr_res.latency_ms)

        nlp_started = time.perf_counter()
        norm = normalize_indic_utterance(
            asr_res.transcript,
            hint_language=language or asr_res.detected_language,
        )
        self._metrics.observe("language_detection", (time.perf_counter() - nlp_started) * 1000)
        self._metrics.record_language(norm.detected_language)

        # Persist ONLY ephemeral privacy-safe metadata (raw audio immediately discarded!)
        now = utc_now()
        media_rec = MultimodalMediaRecord(
            user_id=user_id,
            session_id=session_id
            if (await self._verify_user_and_session(session, user_id, session_id))
            else None,
            media_type="AUDIO",
            mime_type=validated.mime_type,
            byte_size=validated.byte_size,
            duration_seconds=validated.duration_seconds,
            sha256_hash=validated.sha256_hash,
            exif_stripped=False,
            raw_persisted=False,
            consent_verified=consent is not None,
            provider_used=asr_res.provider,
            simulated=asr_res.simulated,
            extracted_payload_json={
                "detected_language": norm.detected_language,
                "is_code_mixed": norm.is_code_mixed,
                "confidence": asr_res.confidence,
            },
            retention_status="EPHEMERAL_DISCARDED",
            retention_expires_at=now + timedelta(seconds=self._settings.media_retention_seconds),
            deleted_at=now,
        )
        session.add(media_rec)
        await session.commit()
        await session.refresh(media_rec)

        return VoiceTranscribeResponse(
            transcript=norm.original_text,
            normalized_text=norm.normalized_text,
            detected_language=norm.detected_language,
            detected_locale=norm.detected_locale,
            detected_script=norm.detected_script,
            is_code_mixed=norm.is_code_mixed,
            preserved_entities=norm.preserved_entities,
            confidence=asr_res.confidence,
            provider=asr_res.provider,
            fallback_used=fallback_used,
            simulated=asr_res.simulated,
            disclaimer=(
                "Primary ASR provider failed; fell back to simulated local ASR."
                if fallback_used
                else asr_res.disclaimer
            ),
            audio_duration_seconds=validated.duration_seconds,
            asr_latency_ms=asr_res.latency_ms,
            media_record_id=media_rec.id,
            retention_status=media_rec.retention_status,
        )

    # ------------------------------------------------------------------
    # TTS Synthesis
    # ------------------------------------------------------------------

    async def synthesize_speech(
        self,
        session: AsyncSession,
        req: VoiceSynthesizeRequest,
    ) -> VoiceSynthesizeResponse:
        self._enforce_rate_limit(req.user_id)
        await self._verify_user_and_session(session, req.user_id, req.session_id)

        lang_code = normalize_language_code(req.language)
        provider = self._select_tts()
        try:
            if req.simulate_provider_failure:
                raise ProviderExecutionError(
                    "Simulated TTS provider failure.", provider=provider.name
                )
            res = await provider.synthesize(
                req.text,
                language=lang_code,
                voice_id=req.voice_id,
                timeout_seconds=self._settings.voice_provider_timeout_seconds,
            )
            self._metrics.observe("tts_first_byte", res.first_byte_latency_ms)
            return VoiceSynthesizeResponse(
                audio_base64=res.audio_base64,
                mime_type=res.mime_type,
                voice_id=res.voice_id,
                language=res.language,
                duration_seconds=res.duration_seconds,
                provider=res.provider,
                fallback_to_text_only=False,
                simulated=res.simulated,
                first_byte_latency_ms=res.first_byte_latency_ms,
                disclaimer=res.disclaimer,
            )
        except ProviderExecutionError as exc:
            self._metrics.record_error(fallback_used=True)
            return VoiceSynthesizeResponse(
                audio_base64=None,
                mime_type=None,
                voice_id=None,
                language=lang_code,
                duration_seconds=0.0,
                provider=provider.name,
                fallback_to_text_only=True,
                simulated=True,
                first_byte_latency_ms=0,
                disclaimer="TTS unavailable; gracefully fell back to text-only response.",
                error_message=str(exc),
            )

    # ------------------------------------------------------------------
    # End-to-End Voice Turn (ASR -> Indic NLP -> LangGraph -> TTS)
    # ------------------------------------------------------------------

    async def execute_voice_turn(
        self,
        session: AsyncSession,
        *,
        agent_engine: Any,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        audio_bytes: bytes | None,
        mime_type: str,
        declared_duration: float | None,
        language: str,
        voice_id: str | None,
        demo_utterance: str | None,
        require_tts: bool = True,
        simulate_asr_failure: bool = False,
        simulate_tts_failure: bool = False,
    ) -> VoiceTurnResponse:
        turn_started = time.perf_counter()
        self._enforce_rate_limit(user_id)
        await self._verify_user_and_session(session, user_id, session_id)
        consent = await self._check_voice_consent(session, user_id, enforce=True)

        selected_lang = normalize_language_code(language)
        asr_ms = 0
        asr_provider_name = "text_fallback"
        asr_simulated = True
        disclaimer_parts: list[str] = []

        if audio_bytes:
            tr = await self.transcribe_audio(
                session,
                user_id=user_id,
                session_id=session_id,
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                language=selected_lang,
                declared_duration=declared_duration,
                demo_utterance=demo_utterance,
                simulate_provider_failure=simulate_asr_failure,
                require_consent=True,
            )
            original_transcript = tr.transcript
            normalized_query = tr.normalized_text
            detected_lang = tr.detected_language
            is_code_mixed = tr.is_code_mixed
            asr_provider_name = tr.provider
            asr_simulated = tr.simulated
            asr_ms = tr.asr_latency_ms
            if tr.disclaimer:
                disclaimer_parts.append(tr.disclaimer)
        else:
            if not demo_utterance or not demo_utterance.strip():
                raise AppError(
                    "Either audio upload or utterance text is required for a voice turn.",
                    error_code="EMPTY_VOICE_TURN",
                    status_code=422,
                )
            norm = normalize_indic_utterance(demo_utterance, hint_language=selected_lang)
            original_transcript = norm.original_text
            normalized_query = norm.normalized_text
            detected_lang = norm.detected_language
            is_code_mixed = norm.is_code_mixed
            self._metrics.record_language(detected_lang)

        # Invoke existing Step 3-6 LangGraph Multi-Agent Orchestrator with normalized query
        llm_started = time.perf_counter()
        chat_resp = await agent_engine.execute_chat(
            db_session=session,
            user_id=user_id,
            session_id=session_id,
            message=normalized_query,
            language=selected_lang,
        )
        llm_ms = int((time.perf_counter() - llm_started) * 1000)
        self._metrics.observe("llm_processing", llm_ms)

        # Frame response in selected language without translating brand/product/merchant names
        chat_resp["message"] = format_response_for_language(chat_resp["message"], selected_lang)
        chat_resp["original_transcript"] = original_transcript
        chat_resp["detected_language"] = detected_lang
        chat_resp["selected_language"] = selected_lang

        # Optional TTS with graceful text-only fallback
        tts_ms = 0
        tts_provider_name = "none"
        tts_simulated = True
        audio_b64: str | None = None
        audio_mime: str | None = None
        text_only_fallback = not require_tts
        final_state = "IDLE"

        if require_tts:
            tts_res = await self.synthesize_speech(
                session,
                VoiceSynthesizeRequest(
                    user_id=user_id,
                    session_id=session_id,
                    text=chat_resp["message"][:500],
                    language=selected_lang,
                    voice_id=voice_id,
                    simulate_provider_failure=simulate_tts_failure,
                ),
            )
            tts_ms = tts_res.first_byte_latency_ms
            tts_provider_name = tts_res.provider
            tts_simulated = tts_res.simulated
            text_only_fallback = tts_res.fallback_to_text_only
            audio_b64 = tts_res.audio_base64
            audio_mime = tts_res.mime_type
            if tts_res.disclaimer:
                disclaimer_parts.append(tts_res.disclaimer)
            if tts_res.fallback_to_text_only:
                final_state = "SPEECH_GENERATION_FAILED"

        total_ms = int((time.perf_counter() - turn_started) * 1000)
        self._metrics.observe("end_to_end_turnaround", total_ms)

        await self._upsert_voice_session(
            session,
            session_id=session_id,
            user_id=user_id,
            state=final_state,
            selected_language=selected_lang,
            detected_language=detected_lang,
            asr_provider=asr_provider_name,
            tts_provider=tts_provider_name,
            consent_verified=consent is not None,
            consent_ref=str(consent.id) if consent else None,
            simulated=asr_simulated or tts_simulated,
            turn_latency_ms=total_ms,
            increment_turns=True,
            metrics_patch={"asr_ms": asr_ms, "llm_ms": llm_ms, "tts_ms": tts_ms},
        )
        await session.commit()

        return VoiceTurnResponse(
            session_id=session_id,
            state=final_state,  # type: ignore[arg-type]
            selected_language=selected_lang,
            detected_language=detected_lang,
            original_transcript=original_transcript,
            normalized_query=normalized_query,
            is_code_mixed=is_code_mixed,
            asr_provider=asr_provider_name,
            asr_simulated=asr_simulated,
            tts_provider=tts_provider_name,
            tts_simulated=tts_simulated,
            text_only_fallback=text_only_fallback,
            audio_base64=audio_b64,
            audio_mime_type=audio_mime,
            chat_response=chat_resp,
            timings_ms={
                "asr_ms": asr_ms,
                "llm_processing_ms": llm_ms,
                "tts_first_byte_ms": tts_ms,
                "end_to_end_turnaround_ms": total_ms,
            },
            consent_verified=consent is not None,
            disclaimer=" | ".join(disclaimer_parts) if disclaimer_parts else None,
        )

    async def interrupt_voice_session(
        self,
        session: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        reason: str,
    ) -> VoiceInterruptResponse:
        await self._verify_user_and_session(session, user_id, session_id)
        meta = (
            await session.execute(
                select(VoiceSessionMetadata).where(VoiceSessionMetadata.session_id == session_id)
            )
        ).scalar_one_or_none()
        prev_state = meta.state if meta else "IDLE"
        await self._upsert_voice_session(
            session,
            session_id=session_id,
            user_id=user_id,
            state="CANCELLED",
            selected_language=meta.selected_language if meta else "en",
            metrics_patch={"last_interrupt_reason": reason},
        )
        await session.commit()
        return VoiceInterruptResponse(
            session_id=session_id,
            previous_state=prev_state,
            state="CANCELLED",
            interrupted=True,
            reason=reason,
        )

    # ------------------------------------------------------------------
    # Multimodal Image-Based Product Discovery (Reuses Step 4 Hybrid Search)
    # ------------------------------------------------------------------

    async def execute_visual_search(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
        image_bytes: bytes,
        mime_type: str,
        filename: str | None = None,
        user_hint: str | None = None,
        max_price: float | None = None,
        limit: int = 5,
        simulate_provider_failure: bool = False,
    ) -> VisualSearchResponse:
        self._enforce_rate_limit(user_id)
        conv = await self._verify_user_and_session(session, user_id, session_id)

        img_started = time.perf_counter()
        validated = validate_and_sanitize_image(image_bytes, content_type=mime_type)
        vision = self._select_vision()
        fallback_used = False
        try:
            if simulate_provider_failure:
                raise ProviderExecutionError(
                    "Simulated vision provider error.", provider=vision.name
                )
            vis_res = await vision.extract_attributes(
                validated.sanitized_bytes,
                mime_type=validated.mime_type,
                filename=filename,
                user_hint=user_hint,
                timeout_seconds=self._settings.voice_provider_timeout_seconds,
            )
        except ProviderExecutionError:
            self._metrics.record_error(fallback_used=True)
            fallback_used = True
            vis_res = await self._demo_vision.extract_attributes(
                validated.sanitized_bytes,
                mime_type=validated.mime_type,
                filename=filename,
                user_hint=user_hint,
                timeout_seconds=self._settings.voice_provider_timeout_seconds,
            )
        img_ms = int((time.perf_counter() - img_started) * 1000)
        self._metrics.observe("image_processing", img_ms)

        # Query existing Step 4 HybridSearchEngine (never a duplicate catalog!)
        search_started = time.perf_counter()
        engine = self._hybrid_search
        if engine is None:
            from app.modules.hybrid_catalog_search.embeddings import EmbeddingProvider
            from app.modules.hybrid_catalog_search.typesense_client import TypesenseSearchAdapter

            engine = HybridSearchEngine(
                embedding_provider=EmbeddingProvider(self._settings),
                typesense_adapter=TypesenseSearchAdapter(self._settings),
            )

        attrs = vis_res.attributes
        search_res = await engine.search(
            session,
            query=attrs.search_query,
            brand=attrs.brand,
            max_price=Decimal(str(max_price)) if max_price is not None else None,
            in_stock=True,
            limit=limit,
        )
        # Relax brand filter if strict brand yielded 0 results
        if not search_res.items and attrs.brand:
            search_res = await engine.search(
                session,
                query=attrs.search_query,
                max_price=Decimal(str(max_price)) if max_price is not None else None,
                in_stock=True,
                limit=limit,
            )
        search_ms = int((time.perf_counter() - search_started) * 1000)
        self._metrics.observe("visual_search", search_ms)

        matches: list[VisualSearchProductMatch] = []
        for idx, item in enumerate(search_res.items[:limit]):
            conf = round(max(0.50, min(0.95, attrs.confidence - (idx * 0.04))), 2)
            matches.append(
                VisualSearchProductMatch(
                    product_id=item.product_id,
                    variant_id=item.variant_id,
                    merchant_id=item.merchant_id,
                    merchant_name=item.merchant_name,
                    name=item.name,
                    brand=item.brand,
                    category=item.category,
                    sku=item.sku,
                    variant_name=item.variant_name,
                    selling_price=str(item.selling_price),
                    mrp=str(item.mrp),
                    currency=item.currency,
                    in_stock=item.in_stock,
                    available_quantity=item.available_quantity,
                    average_rating=str(item.average_rating),
                    image_url=item.image_url,
                    match_confidence=conf,
                    match_explanation=(
                        f"Similarity match on category '{attrs.category}'"
                        + (f", color '{attrs.color}'" if attrs.color else "")
                        + (f", brand '{attrs.brand}'" if attrs.brand else "")
                        + f" ({item.relevance_signals.explanation})."
                    ),
                    add_to_cart_payload={
                        "user_id": str(user_id),
                        "merchant_id": str(item.merchant_id),
                        "product_variant_id": str(item.variant_id),
                        "quantity": 1,
                    },
                )
            )

        now = utc_now()
        expires_at = now + timedelta(seconds=self._settings.media_retention_seconds)
        media_rec = MultimodalMediaRecord(
            user_id=user_id,
            session_id=conv.id if conv else None,
            media_type="IMAGE",
            mime_type=validated.mime_type,
            byte_size=validated.byte_size,
            width_px=validated.width_px,
            height_px=validated.height_px,
            sha256_hash=validated.sha256_hash,
            exif_stripped=validated.exif_stripped,
            raw_persisted=False,
            consent_verified=True,
            provider_used=vis_res.provider,
            simulated=vis_res.simulated,
            extracted_payload_json=attrs.model_dump(mode="json"),
            retention_status="ACTIVE",
            retention_expires_at=expires_at,
        )
        session.add(media_rec)
        await session.commit()
        await session.refresh(media_rec)

        return VisualSearchResponse(
            media_record_id=media_rec.id,
            exif_stripped=validated.exif_stripped,
            width_px=validated.width_px,
            height_px=validated.height_px,
            provider=vis_res.provider,
            simulated=vis_res.simulated,
            similarity_notice=(
                "Vision fallback used. " + vis_res.disclaimer
                if fallback_used
                else vis_res.disclaimer
            ),
            extracted_attributes=attrs,
            total_matches=len(matches),
            products=matches,
            timings_ms={
                "image_processing_ms": img_ms,
                "visual_search_ms": search_ms,
                "total_ms": img_ms + search_ms,
            },
            retention_status=media_rec.retention_status,
            retention_expires_at=media_rec.retention_expires_at,
        )

    async def list_media_records(
        self, session: AsyncSession, *, user_id: uuid.UUID, limit: int = 30
    ) -> list[MediaRecordRead]:
        rows = list(
            (
                await session.execute(
                    select(MultimodalMediaRecord)
                    .where(MultimodalMediaRecord.user_id == user_id)
                    .order_by(MultimodalMediaRecord.created_at.desc())
                    .limit(min(max(limit, 1), 100))
                )
            )
            .scalars()
            .all()
        )
        return [MediaRecordRead.model_validate(r) for r in rows]

    async def purge_expired_media(
        self, session: AsyncSession, *, force_user_id: uuid.UUID | None = None
    ) -> dict[str, int]:
        now = utc_now()
        stmt = select(MultimodalMediaRecord).where(
            MultimodalMediaRecord.retention_status == "ACTIVE"
        )
        if force_user_id is not None:
            stmt = stmt.where(MultimodalMediaRecord.user_id == force_user_id)
        else:
            stmt = stmt.where(MultimodalMediaRecord.retention_expires_at <= now)

        rows = list((await session.execute(stmt)).scalars().all())
        for r in rows:
            r.retention_status = "DELETED"
            r.deleted_at = now
            r.extracted_payload_json = {}
        await session.commit()
        return {"purged_records": len(rows)}


def decode_base64_payload(raw_b64: str) -> bytes:
    cleaned = raw_b64.split(",", 1)[-1].strip()
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise AppError(
            f"Invalid base64 media encoding: {exc}",
            error_code="INVALID_BASE64_MEDIA",
            status_code=422,
        ) from exc
