from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect, status

from app.core.auth import OptionalShopperAuth, assert_actor_owns_user
from app.core.errors import AppError
from app.db.session import DbSession
from app.modules.indic_voice_multimodal.pipeline import (
    VoiceMultimodalPipelineService,
    decode_base64_payload,
)
from app.modules.indic_voice_multimodal.voice_schemas import (
    MediaRecordRead,
    VisualSearchJsonRequest,
    VisualSearchResponse,
    VoiceConsentRequest,
    VoiceConsentResponse,
    VoiceInterruptRequest,
    VoiceInterruptResponse,
    VoiceLanguageInfo,
    VoiceMetricsResponse,
    VoiceProvidersResponse,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
    VoiceTranscribeJsonRequest,
    VoiceTranscribeResponse,
    VoiceTurnJsonRequest,
    VoiceTurnResponse,
)

voice_router = APIRouter(tags=["2. Indic Voice & Multimodal Pipeline"])


def _get_pipeline(request: Request) -> VoiceMultimodalPipelineService:
    svc = getattr(request.app.state, "voice_multimodal_service", None)
    if svc is None:
        svc = VoiceMultimodalPipelineService(
            settings=getattr(request.app.state, "settings", None),
            hybrid_search_engine=getattr(request.app.state, "hybrid_search_engine", None),
        )
        request.app.state.voice_multimodal_service = svc
    return svc


@voice_router.get(
    "/voice/providers",
    response_model=VoiceProvidersResponse,
    summary="List configured and active ASR, TTS, and Vision providers with limits",
)
async def get_voice_providers(request: Request) -> VoiceProvidersResponse:
    return _get_pipeline(request).get_providers_info()


@voice_router.get(
    "/voice/languages",
    response_model=list[VoiceLanguageInfo],
    summary="List all 9 supported Indic languages and locale metadata",
)
async def list_voice_languages(request: Request) -> list[VoiceLanguageInfo]:
    return _get_pipeline(request).list_languages()


@voice_router.get(
    "/voice/metrics",
    response_model=VoiceMetricsResponse,
    summary="Retrieve voice & multimodal latency percentiles (p50/p95/p99) and fallback counts",
)
async def get_voice_metrics(request: Request) -> VoiceMetricsResponse:
    return _get_pipeline(request).metrics.snapshot()


@voice_router.post(
    "/voice/consent",
    response_model=VoiceConsentResponse,
    summary="Grant or revoke DPDP VOICE_PROCESSING consent for microphone audio",
)
async def set_voice_consent(
    payload: VoiceConsentRequest,
    session: DbSession,
    request: Request,
    auth: OptionalShopperAuth,
) -> VoiceConsentResponse:
    assert_actor_owns_user(auth, payload.user_id)
    return await _get_pipeline(request).set_voice_consent(session, payload)


@voice_router.post(
    "/voice/transcribe",
    response_model=VoiceTranscribeResponse,
    summary="Transcribe uploaded audio (multipart or JSON base64) with Indic normalization",
)
async def transcribe_voice(
    session: DbSession,
    request: Request,
) -> VoiceTranscribeResponse:
    svc = _get_pipeline(request)
    ct = (request.headers.get("content-type") or "").lower()
    if ct.startswith("multipart/form-data"):
        form = await request.form()
        file_obj = form.get("file")
        if file_obj is None or not hasattr(file_obj, "read"):
            raise AppError(
                "Missing multipart 'file' upload.", error_code="MISSING_AUDIO_FILE", status_code=422
            )
        audio_bytes = await file_obj.read()
        mime = getattr(file_obj, "content_type", None) or "audio/wav"
        raw_uid = str(form.get("user_id") or "")
        raw_sid = form.get("session_id")
        try:
            user_id = uuid.UUID(raw_uid)
            session_id = uuid.UUID(str(raw_sid)) if raw_sid else None
        except ValueError as exc:
            raise AppError(
                "Invalid UUID in form fields.", error_code="INVALID_UUID", status_code=422
            ) from exc
        dur_raw = form.get("duration_seconds")
        duration = float(str(dur_raw)) if dur_raw else None
        return await svc.transcribe_audio(
            session,
            user_id=user_id,
            session_id=session_id,
            audio_bytes=audio_bytes,
            mime_type=mime,
            language=str(form.get("language")) if form.get("language") else None,
            declared_duration=duration,
            demo_utterance=str(form.get("demo_utterance")) if form.get("demo_utterance") else None,
            simulate_provider_failure=str(form.get("simulate_provider_failure") or "").lower()
            == "true",
        )

    body = VoiceTranscribeJsonRequest.model_validate(await request.json())
    audio_bytes = decode_base64_payload(body.audio_base64)
    return await svc.transcribe_audio(
        session,
        user_id=body.user_id,
        session_id=body.session_id,
        audio_bytes=audio_bytes,
        mime_type=body.mime_type,
        language=body.language,
        declared_duration=body.duration_seconds,
        demo_utterance=body.demo_utterance,
        simulate_provider_failure=body.simulate_provider_failure,
    )


@voice_router.post(
    "/voice/synthesize",
    response_model=VoiceSynthesizeResponse,
    summary="Synthesize speech via configured TTS provider with graceful text-only fallback",
)
async def synthesize_voice(
    payload: VoiceSynthesizeRequest,
    session: DbSession,
    request: Request,
) -> VoiceSynthesizeResponse:
    return await _get_pipeline(request).synthesize_speech(session, payload)


@voice_router.post(
    "/voice/turn",
    response_model=VoiceTurnResponse,
    summary="Run full voice conversation turn (ASR -> Indic NLP -> LangGraph Agents -> TTS)",
)
async def voice_turn(
    session: DbSession,
    request: Request,
) -> VoiceTurnResponse:
    svc = _get_pipeline(request)
    agent_engine = request.app.state.agent_engine
    ct = (request.headers.get("content-type") or "").lower()
    if ct.startswith("multipart/form-data"):
        form = await request.form()
        file_obj = form.get("file")
        audio_bytes = (
            await file_obj.read() if (file_obj is not None and hasattr(file_obj, "read")) else None
        )
        mime = getattr(file_obj, "content_type", None) or "audio/wav"
        try:
            user_id = uuid.UUID(str(form.get("user_id") or ""))
            session_id = uuid.UUID(str(form.get("session_id") or ""))
        except ValueError as exc:
            raise AppError(
                "Invalid user_id or session_id UUID.", error_code="INVALID_UUID", status_code=422
            ) from exc
        dur_raw = form.get("duration_seconds")
        return await svc.execute_voice_turn(
            session,
            agent_engine=agent_engine,
            user_id=user_id,
            session_id=session_id,
            audio_bytes=audio_bytes,
            mime_type=mime,
            declared_duration=float(str(dur_raw)) if dur_raw else None,
            language=str(form.get("language") or "en"),
            voice_id=str(form.get("voice_id")) if form.get("voice_id") else None,
            demo_utterance=str(form.get("demo_utterance")) if form.get("demo_utterance") else None,
            require_tts=str(form.get("require_tts") or "true").lower() != "false",
            simulate_asr_failure=str(form.get("simulate_asr_failure") or "").lower() == "true",
            simulate_tts_failure=str(form.get("simulate_tts_failure") or "").lower() == "true",
        )

    body = VoiceTurnJsonRequest.model_validate(await request.json())
    audio_bytes = decode_base64_payload(body.audio_base64) if body.audio_base64 else None
    return await svc.execute_voice_turn(
        session,
        agent_engine=agent_engine,
        user_id=body.user_id,
        session_id=body.session_id,
        audio_bytes=audio_bytes,
        mime_type=body.mime_type,
        declared_duration=body.duration_seconds,
        language=body.language,
        voice_id=body.voice_id,
        demo_utterance=body.demo_utterance,
        require_tts=body.require_tts,
        simulate_asr_failure=body.simulate_asr_failure,
        simulate_tts_failure=body.simulate_tts_failure,
    )


@voice_router.post(
    "/voice/sessions/{session_id}/interrupt",
    response_model=VoiceInterruptResponse,
    summary="Interrupt active speech playback or cancel an in-progress voice turn (barge-in)",
)
async def interrupt_voice_session(
    session_id: uuid.UUID,
    payload: VoiceInterruptRequest,
    session: DbSession,
    request: Request,
) -> VoiceInterruptResponse:
    return await _get_pipeline(request).interrupt_voice_session(
        session,
        session_id=session_id,
        user_id=payload.user_id,
        reason=payload.reason,
    )


@voice_router.websocket("/voice/stream")
async def voice_stream_ws(websocket: WebSocket) -> None:
    """Chunked WebSocket voice session lifecycle with barge-in interruption support."""
    await websocket.accept()
    state = "IDLE"
    buffer = bytearray()
    try:
        await websocket.send_json({"event": "state", "state": state})
        while True:
            msg: dict[str, Any] = await websocket.receive_json()
            ev_type = str(msg.get("type") or "").lower()
            if ev_type == "start":
                buffer.clear()
                state = "LISTENING"
                await websocket.send_json({"event": "state", "state": state})
            elif ev_type == "audio_chunk":
                b64 = msg.get("chunk_base64")
                if isinstance(b64, str) and b64:
                    buffer.extend(decode_base64_payload(b64))
                await websocket.send_json(
                    {"event": "chunk_ack", "bytes_buffered": len(buffer), "state": state}
                )
            elif ev_type in {"interrupt", "cancel"}:
                buffer.clear()
                state = "CANCELLED"
                await websocket.send_json(
                    {
                        "event": "interrupted",
                        "state": state,
                        "reason": msg.get("reason", "barge_in"),
                    }
                )
                state = "IDLE"
                await websocket.send_json({"event": "state", "state": state})
            elif ev_type == "end":
                state = "TRANSCRIBING"
                await websocket.send_json({"event": "state", "state": state})
                await websocket.send_json(
                    {
                        "event": "ready_for_turn",
                        "bytes_received": len(buffer),
                        "state": "IDLE",
                    }
                )
                buffer.clear()
                state = "IDLE"
            else:
                await websocket.send_json(
                    {"event": "error", "message": f"Unknown event '{ev_type}'"}
                )
    except WebSocketDisconnect:
        return


@voice_router.post(
    "/multimodal/visual-search",
    response_model=VisualSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload product image, strip EXIF, extract visual attributes, and search catalog",
)
async def visual_search(
    session: DbSession,
    request: Request,
) -> VisualSearchResponse:
    svc = _get_pipeline(request)
    ct = (request.headers.get("content-type") or "").lower()
    if ct.startswith("multipart/form-data"):
        form = await request.form()
        file_obj = form.get("file")
        if file_obj is None or not hasattr(file_obj, "read"):
            raise AppError(
                "Missing multipart image 'file'.", error_code="MISSING_IMAGE_FILE", status_code=422
            )
        img_bytes = await file_obj.read()
        mime = getattr(file_obj, "content_type", None) or "image/png"
        fname = getattr(file_obj, "filename", None)
        try:
            user_id = uuid.UUID(str(form.get("user_id") or ""))
            raw_sid = form.get("session_id")
            session_id = uuid.UUID(str(raw_sid)) if raw_sid else None
        except ValueError as exc:
            raise AppError(
                "Invalid UUID in form fields.", error_code="INVALID_UUID", status_code=422
            ) from exc
        max_p_raw = form.get("max_price")
        lim_raw = form.get("limit")
        return await svc.execute_visual_search(
            session,
            user_id=user_id,
            session_id=session_id,
            image_bytes=img_bytes,
            mime_type=mime,
            filename=fname,
            user_hint=str(form.get("user_hint")) if form.get("user_hint") else None,
            max_price=float(str(max_p_raw)) if max_p_raw else None,
            limit=int(str(lim_raw)) if lim_raw else 5,
            simulate_provider_failure=str(form.get("simulate_provider_failure") or "").lower()
            == "true",
        )

    body = VisualSearchJsonRequest.model_validate(await request.json())
    img_bytes = decode_base64_payload(body.image_base64)
    return await svc.execute_visual_search(
        session,
        user_id=body.user_id,
        session_id=body.session_id,
        image_bytes=img_bytes,
        mime_type=body.mime_type,
        filename=body.filename,
        user_hint=body.user_hint,
        max_price=body.max_price,
        limit=body.limit,
        simulate_provider_failure=body.simulate_provider_failure,
    )


@voice_router.get(
    "/multimodal/media",
    response_model=list[MediaRecordRead],
    summary="List short-lived audio/image processing metadata and retention status for a user",
)
async def list_media_records(
    user_id: Annotated[uuid.UUID, Query()],
    session: DbSession,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[MediaRecordRead]:
    return await _get_pipeline(request).list_media_records(session, user_id=user_id, limit=limit)


@voice_router.post(
    "/multimodal/retention/purge",
    summary="Purge expired short-lived multimodal media metadata records",
)
async def purge_expired_media(
    session: DbSession,
    request: Request,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, int]:
    return await _get_pipeline(request).purge_expired_media(session, force_user_id=user_id)
