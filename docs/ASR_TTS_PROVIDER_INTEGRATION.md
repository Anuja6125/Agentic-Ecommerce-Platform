# ASR, TTS & Vision Provider Integration

This document details the provider-independent protocols, live provider adapters, configuration flags, fallback hierarchy, and honest simulator boundaries in `backend/app/modules/indic_voice_multimodal/providers.py`.

## 1. Provider Protocols

All external speech and vision integrations sit behind narrow structural `Protocol` interfaces so the core pipeline has zero vendor lock-in:

- **`SpeechToTextProvider`**: `transcribe(audio_bytes, mime_type, language=None, demo_utterance=None) -> ASRResult`
- **`TextToSpeechProvider`**: `synthesize(text, language, voice_id=None) -> TTSResult`
- **`ImageUnderstandingProvider`**: `extract_attributes(image_bytes, mime_type, filename=None, user_hint=None) -> VisionExtractionResult`

## 2. Configured Adapters

### Speech-to-Text (ASR)
| Provider Key | Adapter Class | Live Credentials Required | Status in Local Demo |
|---|---|---|---|
| `sarvam` | `SarvamASRAdapter` | `SARVAM_API_KEY` | Ready when key is set (`saarika:v2`) |
| `bhashini` | `BhashiniASRAdapter` | `BHASHINI_API_KEY` + `BHASHINI_USER_ID` | Ready when credentials are set |
| `local_demo` | `LocalDemoASRAdapter` | None | Active default when no live credentials exist; sets `simulated=True` and explicit disclaimer |

### Text-to-Speech (TTS)
| Provider Key | Adapter Class | Live Credentials Required | Status in Local Demo |
|---|---|---|---|
| `sarvam` | `SarvamTTSAdapter` | `SARVAM_API_KEY` | Ready when key is set (`bulbul:v1`, configurable voice) |
| `bhashini` | `BhashiniTTSAdapter` | `BHASHINI_API_KEY` + `BHASHINI_USER_ID` | Ready when credentials are set |
| `local_demo` | `LocalDemoTTSAdapter` | None | Generates valid playable PCM `audio/wav` audio (`RIFF...WAVE`) and marks `simulated=True` with explicit disclaimer |

### Multimodal Vision
| Provider Key | Adapter Class | Live Credentials Required | Status in Local Demo |
|---|---|---|---|
| `litellm_vision` | `LiteLLMVisionAdapter` | `OPENAI_API_KEY` / `GEMINI_API_KEY` / `QWEN_API_KEY` | Ready when a vision-capable LiteLLM model & key are set |
| `local_demo` | `LocalDemoVisionAdapter` | None | Deterministic filename/hint/color-bucket attribute extraction; sets `simulated=True` and similarity notice |

## 3. Environment Configuration (`backend/app/core/config.py`)

All provider secrets are environment-only and never exposed to the frontend:

```env
VOICE_ASR_PROVIDER=local_demo        # sarvam | bhashini | local_demo
VOICE_TTS_PROVIDER=local_demo        # sarvam | bhashini | local_demo
VISION_PROVIDER=local_demo           # litellm_vision | local_demo
VOICE_PROVIDER_TIMEOUT_SECONDS=8.0
VOICE_FALLBACK_TO_LOCAL_DEMO=true
VOICE_MAX_AUDIO_BYTES=5242880        # 5 MiB
VOICE_MAX_AUDIO_DURATION_SECONDS=60.0
VISION_MAX_IMAGE_BYTES=5242880       # 5 MiB
VISION_MAX_IMAGE_DIMENSION_PX=4096
VOICE_MEDIA_RETENTION_SECONDS=3600
VOICE_RATE_LIMIT_PER_MINUTE=60
SARVAM_API_KEY=
BHASHINI_API_KEY=
BHASHINI_USER_ID=
VISION_MODEL_NAME=
```

## 4. Timeout, Error Handling & Fallback Policy

1. **ASR Failure / Timeout**:
   - Every provider call is wrapped in `asyncio.wait_for(..., timeout=voice_provider_timeout_seconds)`.
   - On `ProviderExecutionError` or `TimeoutError`, `metrics.record_error()` is incremented.
   - If `VOICE_FALLBACK_TO_LOCAL_DEMO=true`, the pipeline falls back to `LocalDemoASRAdapter`, increments `metrics.record_fallback()`, sets `fallback_used=True`, and surfaces an explicit disclosure.
   - If fallback is disabled, HTTP `503 ASR_PROVIDER_FAILED` is returned cleanly.
2. **TTS Failure / Text-Only Fallback**:
   - If TTS fails or times out (`simulate_tts_failure=True` or live provider outage), the shopping response is **never lost**.
   - The pipeline returns `state="SPEECH_GENERATION_FAILED"`, `text_only_fallback=True`, `audio_base64=None`, and the complete structured LangGraph text + product response.
3. **Vision Provider Failure**:
   - Falls back to `LocalDemoVisionAdapter` when `VOICE_FALLBACK_TO_LOCAL_DEMO=true` (recording error + fallback metrics), or returns `503 VISION_PROVIDER_FAILED`.

## 5. Simulator Limitations

- `LocalDemoASRAdapter` never fabricates live speech recognition; it echoes the user-supplied `demo_utterance` (or safe default prompt) and sets `simulated=True`.
- `LocalDemoTTSAdapter` synthesizes a short deterministic PCM WAV tone so browser `<audio>` controls, playback state, and barge-in interruption work end-to-end without external APIs; it is explicitly labeled as simulated and not a neural Indic voice.
- `LocalDemoVisionAdapter` inspects pixel RGB averages, dimensions, filename tokens, and user hints rather than running a neural VLM.
