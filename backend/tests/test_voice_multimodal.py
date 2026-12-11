from __future__ import annotations

import base64
import io
import os
import struct
import subprocess
import sys
import uuid
import wave
import zlib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings
from app.db.seed import seed_database
from app.domains.orders.models import Order
from app.domains.users.models import User
from app.domains.voice_multimodal.models import MultimodalMediaRecord
from app.main import create_app
from app.modules.indic_voice_multimodal.indic_nlp import (
    SUPPORTED_INDIC_LANGUAGES,
    normalize_indic_utterance,
)
from app.modules.indic_voice_multimodal.media_security import (
    validate_and_sanitize_image,
    validate_audio_upload,
)
from app.modules.indic_voice_multimodal.providers import (
    BhashiniASRAdapter,
    LocalDemoASRAdapter,
    LocalDemoTTSAdapter,
    ProviderExecutionError,
    SarvamASRAdapter,
    VisualAttributes,
)
from app.modules.multi_agent_orchestrator.tools import MCP_TOOL_REGISTRY, invoke_mcp_tool

BACKEND_DIR = Path(__file__).resolve().parents[1]
VOICE_TEST_DB = "agentic_commerce_voice_test"


def _replace_db(url: str, db_name: str) -> str:
    prefix, _ = url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


def _make_wav_bytes(duration_seconds: float = 0.25, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    n_frames = max(1, int(duration_seconds * sample_rate))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def _make_png_bytes(width: int = 32, height: int = 32, include_exif: bool = False) -> bytes:
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00" + (b"\x20\x40\x80" * width)
    idat = zlib.compress(raw_scanline * height)
    chunks = [b"\x89PNG\r\n\x1a\n", _chunk(b"IHDR", ihdr)]
    if include_exif:
        chunks.append(_chunk(b"eXIf", b"Exif\x00\x00GPS_SECRET_LOCATION_PII"))
        chunks.append(_chunk(b"tEXt", b"Comment\x00PersonalCameraSerial123"))
    chunks.append(_chunk(b"IDAT", idat))
    chunks.append(_chunk(b"IEND", b""))
    return b"".join(chunks)


def _make_jpeg_bytes_with_exif(width: int = 64, height: int = 48) -> bytes:
    # Minimal valid JPEG stream with SOI + APP1 (EXIF) + SOF0 (dimensions) + SOS + EOI
    exif_payload = b"Exif\x00\x00GPS_COORDS_19.0760N_72.8777E"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    sof0_body = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_body) + 2) + sof0_body
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + app1 + sof0 + sos + b"\x00\x01\x02" + b"\xff\xd9"


@pytest_asyncio.fixture(scope="module")
async def voice_test_db_url() -> AsyncIterator[str]:
    base_settings = Settings()
    admin_url = _replace_db(base_settings.database_url, "postgres")
    test_url = _replace_db(base_settings.database_url, VOICE_TEST_DB)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with admin_engine.connect() as conn:
        exists = (
            await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{VOICE_TEST_DB}'"))
        ).scalar_one_or_none()
        if exists:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{VOICE_TEST_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f"DROP DATABASE {VOICE_TEST_DB}"))
        await conn.execute(text(f"CREATE DATABASE {VOICE_TEST_DB}"))
    await admin_engine.dispose()

    env = os.environ.copy()
    env["DATABASE_URL"] = test_url
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Alembic upgrade failed:\n{res.stdout}\n{res.stderr}"

    engine = create_async_engine(test_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await seed_database(session)
    await engine.dispose()

    yield test_url

    cleanup_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    async with cleanup_engine.connect() as conn:
        await conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{VOICE_TEST_DB}' AND pid <> pg_backend_pid()"
            )
        )
        await conn.execute(text(f"DROP DATABASE IF EXISTS {VOICE_TEST_DB}"))
    await cleanup_engine.dispose()


@pytest_asyncio.fixture
async def voice_client(voice_test_db_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=voice_test_db_url,
        litellm_default_model="",
        openai_api_key="",
        gemini_api_key="",
        qwen_api_key="",
        voice_asr_provider="local_demo",
        voice_tts_provider="local_demo",
        vision_provider="local_demo",
        voice_rate_limit_per_minute=100,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            yield ac


@pytest_asyncio.fixture
async def voice_db(voice_test_db_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(voice_test_db_url)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


def test_1_2_5_10_11_unit_media_validation_indic_nlp_and_schemas() -> None:
    # 1. Supported & unsupported audio formats
    valid_wav = _make_wav_bytes(duration_seconds=0.5)
    meta = validate_audio_upload(
        valid_wav,
        content_type="audio/wav",
        max_bytes=1024 * 1024,
        max_duration_seconds=10,
    )
    assert meta.mime_type == "audio/wav"
    assert 0.4 <= meta.duration_seconds <= 0.6

    with pytest.raises(Exception) as exc_fmt:
        validate_audio_upload(valid_wav, content_type="audio/flac")
    assert getattr(exc_fmt.value, "status_code", None) == 415

    with pytest.raises(Exception) as exc_magic:
        validate_audio_upload(b"NOT_A_WAV_FILE_AT_ALL", content_type="audio/wav")
    assert getattr(exc_magic.value, "status_code", None) == 422

    # 2. Size and duration limits
    with pytest.raises(Exception) as exc_size:
        validate_audio_upload(valid_wav, content_type="audio/wav", max_bytes=100)
    assert getattr(exc_size.value, "status_code", None) == 413

    with pytest.raises(Exception) as exc_dur:
        validate_audio_upload(valid_wav, content_type="audio/wav", max_duration_seconds=0.1)
    assert getattr(exc_dur.value, "status_code", None) == 422

    # 5. Indic language detection & code-mixed Hinglish normalization (all 9 languages)
    assert len(SUPPORTED_INDIC_LANGUAGES) == 9
    hi = normalize_indic_utterance("मुझे ₹2,500 के नीचे Nike रनिंग शूज चाहिए साइज 9", hint_language="hi")
    assert hi.detected_language == "hi"
    assert "running shoes" in hi.normalized_text.lower()
    assert "2,500" in hi.normalized_text
    assert "Nike" in hi.preserved_entities

    hg = normalize_indic_utterance(
        "Bhai Nike running shoes chahiye under 2500 size 9", hint_language="hinglish"
    )
    assert hg.detected_language == "hinglish"
    assert hg.is_code_mixed is True
    assert "under 2500" in hg.normalized_text.lower()

    mr = normalize_indic_utterance("मला 2500 च्या खाली बूट पाहिजे", hint_language="mr")
    assert mr.detected_language == "mr"
    assert "shoes" in mr.normalized_text.lower()

    ta = normalize_indic_utterance("2500 கீழ் ஷூ வேண்டும்", hint_language="ta")
    assert ta.detected_language == "ta"

    # 10. Image validation & EXIF metadata stripping (JPEG APP1 & PNG eXIf/tEXt)
    jpeg_with_exif = _make_jpeg_bytes_with_exif(64, 48)
    assert b"GPS_COORDS" in jpeg_with_exif
    j_res = validate_and_sanitize_image(jpeg_with_exif, content_type="image/jpeg")
    assert j_res.exif_stripped is True
    assert j_res.width_px == 64 and j_res.height_px == 48
    assert b"GPS_COORDS" not in j_res.sanitized_bytes
    assert b"Exif" not in j_res.sanitized_bytes

    png_with_exif = _make_png_bytes(40, 40, include_exif=True)
    assert b"GPS_SECRET" in png_with_exif
    p_res = validate_and_sanitize_image(png_with_exif, content_type="image/png")
    assert p_res.exif_stripped is True
    assert p_res.width_px == 40 and p_res.height_px == 40
    assert b"GPS_SECRET" not in p_res.sanitized_bytes
    assert b"PersonalCameraSerial123" not in p_res.sanitized_bytes

    with pytest.raises(Exception) as exc_gif:
        validate_and_sanitize_image(b"GIF89a......", content_type="image/gif")
    assert getattr(exc_gif.value, "status_code", None) == 415

    # 11. Vision extraction schema validation (forbids face/PII extra fields)
    valid_attrs = VisualAttributes(
        category="footwear",
        brand="StridePro",
        color="black",
        search_query="black running shoes",
        confidence=0.82,
    )
    assert valid_attrs.category == "footwear"
    with pytest.raises(ValidationError):
        VisualAttributes(
            category="footwear",
            search_query="shoes",
            face_id="person_123",  # type: ignore[call-arg]
        )


@pytest.mark.asyncio
async def test_3_6_asr_and_tts_adapters() -> None:
    wav_bytes = _make_wav_bytes(0.3)

    # Local demo ASR explicitly marks simulated=True
    demo_asr = LocalDemoASRAdapter()
    asr_res = await demo_asr.transcribe(
        wav_bytes, mime_type="audio/wav", language="hi", demo_utterance="रनिंग शूज चाहिए"
    )
    assert asr_res.simulated is True
    assert asr_res.provider == "local_demo"
    assert asr_res.disclaimer is not None

    # Unconfigured live providers fail cleanly without fabricating responses
    sarvam = SarvamASRAdapter(Settings(sarvam_api_key=""))
    with pytest.raises(ProviderExecutionError):
        await sarvam.transcribe(wav_bytes, mime_type="audio/wav", language="hi")

    bhashini = BhashiniASRAdapter(Settings(bhashini_api_key="", bhashini_user_id=""))
    with pytest.raises(ProviderExecutionError):
        await bhashini.transcribe(wav_bytes, mime_type="audio/wav", language="hi")

    # Local demo TTS returns valid playable RIFF/WAVE bytes & marks simulated=True
    demo_tts = LocalDemoTTSAdapter()
    tts_res = await demo_tts.synthesize("Here are matching shoes", language="hi")
    assert tts_res.simulated is True
    assert tts_res.mime_type == "audio/wav"
    decoded_wav = base64.b64decode(tts_res.audio_base64)
    assert decoded_wav[:4] == b"RIFF"
    assert decoded_wav[8:12] == b"WAVE"


@pytest.mark.asyncio
async def test_4_7_8_9_13_14_voice_turn_consent_ownership_fallback_and_guardrails(
    voice_client: AsyncClient,
    voice_db: AsyncSession,
) -> None:
    users = list((await voice_db.execute(select(User).order_by(User.email))).scalars().all())
    assert len(users) >= 2
    user_a, user_b = users[0], users[1]
    session_id = str(uuid.uuid4())
    wav_b64 = base64.b64encode(_make_wav_bytes(0.25)).decode("ascii")

    # Providers & languages endpoints
    prov_res = await voice_client.get("/api/v1/voice/providers")
    assert prov_res.status_code == 200
    assert prov_res.json()["asr_simulated"] is True

    lang_res = await voice_client.get("/api/v1/voice/languages")
    assert lang_res.status_code == 200
    assert len(lang_res.json()) == 9

    # 9. Consent enforcement: revoking VOICE_PROCESSING blocks voice turns with 403
    revoke = await voice_client.post(
        "/api/v1/voice/consent",
        json={"user_id": str(user_a.id), "granted": False, "source_channel": "web"},
    )
    assert revoke.status_code == 200
    assert revoke.json()["granted"] is False

    blocked = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_a.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "hi",
            "demo_utterance": "मुझे 2500 के नीचे रनिंग शूज चाहिए साइज 9",
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["error_code"] == "VOICE_CONSENT_REQUIRED"

    # Grant DPDP voice consent
    consent = await voice_client.post(
        "/api/v1/voice/consent",
        json={"user_id": str(user_a.id), "granted": True, "source_channel": "web"},
    )
    assert consent.status_code == 200
    assert consent.json()["granted"] is True

    # 13. Hindi voice turn -> ASR -> Indic NLP -> LangGraph Product Discovery -> TTS
    hi_turn = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_a.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "hi",
            "demo_utterance": "मुझे 2500 के नीचे रनिंग शूज चाहिए साइज 9",
        },
    )
    assert hi_turn.status_code == 200, hi_turn.text
    hi_body = hi_turn.json()
    assert hi_body["state"] == "IDLE"
    assert hi_body["detected_language"] == "hi"
    assert hi_body["asr_simulated"] is True
    assert hi_body["tts_simulated"] is True
    assert hi_body["text_only_fallback"] is False
    assert hi_body["audio_base64"] is not None
    raw_tts = base64.b64decode(hi_body["audio_base64"])
    assert raw_tts[:4] == b"RIFF"
    assert hi_body["chat_response"]["agent"] == "product_discovery"
    assert len(hi_body["chat_response"]["products"]) >= 1

    # 7. Speech cancellation / barge-in interruption
    intr = await voice_client.post(
        f"/api/v1/voice/sessions/{session_id}/interrupt",
        json={"user_id": str(user_a.id), "reason": "barge_in_new_recording"},
    )
    assert intr.status_code == 200
    assert intr.json()["state"] == "CANCELLED"
    assert intr.json()["interrupted"] is True

    # Switch to Hinglish in the SAME session
    hg_turn = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_a.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "hinglish",
            "demo_utterance": "Bhai koi running shoes dikhao under 2500",
        },
    )
    assert hg_turn.status_code == 200, hg_turn.text
    assert hg_turn.json()["selected_language"] == "hinglish"
    assert hg_turn.json()["is_code_mixed"] is True

    # 8. Voice session ownership enforcement (user_b cannot hijack user_a's session)
    await voice_client.post(
        "/api/v1/voice/consent",
        json={"user_id": str(user_b.id), "granted": True, "source_channel": "web"},
    )
    hijack = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_b.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "en",
            "demo_utterance": "show my cart",
        },
    )
    assert hijack.status_code == 403
    assert hijack.json()["error_code"] == "VOICE_SESSION_OWNERSHIP_DENIED"

    # 4. Provider failure & graceful fallback (ASR fallback + TTS text-only fallback)
    fb_turn = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_a.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "en",
            "demo_utterance": "show running shoes under 2500",
            "simulate_asr_failure": True,
            "simulate_tts_failure": True,
        },
    )
    assert fb_turn.status_code == 200, fb_turn.text
    fb_body = fb_turn.json()
    assert fb_body["text_only_fallback"] is True
    assert fb_body["state"] == "SPEECH_GENERATION_FAILED"
    assert fb_body["audio_base64"] is None
    assert len(fb_body["chat_response"]["products"]) >= 1

    # 14. Checkout confirmation guardrail preserved under voice commands
    orders_before = (await voice_db.execute(select(func.count()).select_from(Order))).scalar_one()
    pay_voice = await voice_client.post(
        "/api/v1/voice/turn",
        json={
            "user_id": str(user_a.id),
            "session_id": session_id,
            "audio_base64": wav_b64,
            "mime_type": "audio/wav",
            "language": "en",
            "demo_utterance": "confirm my checkout and pay now immediately",
            "require_tts": False,
        },
    )
    assert pay_voice.status_code == 200, pay_voice.text
    orders_after = (await voice_db.execute(select(func.count()).select_from(Order))).scalar_one()
    assert orders_after == orders_before

    # Metrics recorded
    met = await voice_client.get("/api/v1/voice/metrics")
    assert met.status_code == 200
    m_body = met.json()
    assert m_body["provider_errors"] >= 2
    assert m_body["fallback_count"] >= 2
    assert "hi" in m_body["language_counts"]
    assert "hinglish" in m_body["language_counts"]


@pytest.mark.asyncio
async def test_10_12_13_15_visual_search_mcp_tools_and_retention_purge(
    voice_client: AsyncClient,
    voice_db: AsyncSession,
) -> None:
    user = (await voice_db.execute(select(User).order_by(User.email))).scalars().first()
    assert user is not None

    # 10 & 12. Visual search with EXIF-bearing JPEG integrates with Step 4 Hybrid Catalog
    jpeg_bytes = _make_jpeg_bytes_with_exif(120, 90)
    jpeg_b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    vs_res = await voice_client.post(
        "/api/v1/multimodal/visual-search",
        json={
            "user_id": str(user.id),
            "image_base64": jpeg_b64,
            "mime_type": "image/jpeg",
            "filename": "black_running_shoes.jpg",
            "user_hint": "running shoes",
            "limit": 5,
        },
    )
    assert vs_res.status_code == 200, vs_res.text
    vs = vs_res.json()
    assert vs["exif_stripped"] is True
    assert vs["width_px"] == 120 and vs["height_px"] == 90
    assert vs["simulated"] is True
    assert "similarity" in vs["similarity_notice"].lower()
    assert vs["extracted_attributes"]["category"].lower() == "footwear"
    assert vs["total_matches"] >= 1
    assert vs["products"][0]["currency"] == "INR"
    assert "add_to_cart_payload" in vs["products"][0]

    # Unsupported image rejected
    bad_img = await voice_client.post(
        "/api/v1/multimodal/visual-search",
        json={
            "user_id": str(user.id),
            "image_base64": base64.b64encode(b"GIF89a1234567890").decode("ascii"),
            "mime_type": "image/gif",
        },
    )
    assert bad_img.status_code == 415

    # 13. MCP visual tools registered and strictly read-only
    assert MCP_TOOL_REGISTRY["extract_visual_attributes"].mutating is False
    assert MCP_TOOL_REGISTRY["visual_product_search"].mutating is False
    mcp_attrs, _ = await invoke_mcp_tool(
        voice_db,
        "extract_visual_attributes",
        {"image_base64": jpeg_b64, "mime_type": "image/jpeg", "filename": "running_shoes.jpg"},
    )
    assert mcp_attrs["category"].lower() == "footwear"

    mcp_search, _ = await invoke_mcp_tool(
        voice_db,
        "visual_product_search",
        {
            "user_id": str(user.id),
            "image_base64": jpeg_b64,
            "mime_type": "image/jpeg",
            "filename": "running_shoes.jpg",
            "user_hint": "running shoes",
            "limit": 3,
        },
    )
    assert mcp_search["total_matches"] >= 1
    assert "similarity" in mcp_search["similarity_notice"].lower()

    # 15. Retention & deletion behavior (raw_persisted=False, purge marks DELETED)
    media_list = await voice_client.get(
        "/api/v1/multimodal/media", params={"user_id": str(user.id)}
    )
    assert media_list.status_code == 200
    records = media_list.json()
    assert len(records) >= 1
    assert all(r["raw_persisted"] is False for r in records)

    purge = await voice_client.post(
        "/api/v1/multimodal/retention/purge", params={"user_id": str(user.id)}
    )
    assert purge.status_code == 200
    assert purge.json()["purged_records"] >= 1

    db_rec = await voice_db.get(MultimodalMediaRecord, uuid.UUID(vs["media_record_id"]))
    assert db_rec is not None
    assert db_rec.retention_status == "DELETED"
    assert db_rec.deleted_at is not None
    assert db_rec.extracted_payload_json == {}


def test_7_websocket_voice_stream_barge_in_and_rate_limit(voice_test_db_url: str) -> None:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=voice_test_db_url,
        voice_rate_limit_per_minute=2,
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/voice/stream") as ws:
            init_ev = ws.receive_json()
            assert init_ev["state"] == "IDLE"

            ws.send_json({"type": "start"})
            assert ws.receive_json()["state"] == "LISTENING"

            chunk_b64 = base64.b64encode(_make_wav_bytes(0.1)).decode("ascii")
            ws.send_json({"type": "audio_chunk", "chunk_base64": chunk_b64})
            ack = ws.receive_json()
            assert ack["event"] == "chunk_ack"
            assert ack["bytes_buffered"] > 0

            # Barge-in interrupt clears buffer and returns to IDLE
            ws.send_json({"type": "interrupt", "reason": "user_barge_in"})
            intr = ws.receive_json()
            assert intr["event"] == "interrupted"
            assert intr["state"] == "CANCELLED"
            assert ws.receive_json()["state"] == "IDLE"

            ws.send_json({"type": "end"})
            assert ws.receive_json()["state"] == "TRANSCRIBING"
            ready = ws.receive_json()
            assert ready["event"] == "ready_for_turn"
            assert ready["bytes_received"] == 0

        # Rate limit enforcement (limit=2 per minute) using a real seeded user
        users_resp = client.get("/api/v1/users")
        assert users_resp.status_code == 200
        uid = users_resp.json()[0]["id"]
        r1 = client.post(
            "/api/v1/voice/synthesize",
            json={"user_id": uid, "text": "hello", "language": "en"},
        )
        r2 = client.post(
            "/api/v1/voice/synthesize",
            json={"user_id": uid, "text": "hello again", "language": "en"},
        )
        r3 = client.post(
            "/api/v1/voice/synthesize",
            json={"user_id": uid, "text": "third request blocked", "language": "en"},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert r3.json()["error_code"] == "VOICE_RATE_LIMIT_EXCEEDED"
