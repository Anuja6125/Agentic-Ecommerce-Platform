# Indic Voice & Multimodal Discovery Architecture

> **Step 08 Deliverable** — Voice-first, multilingual, code-mixed Indic commerce and multimodal visual discovery integrated directly with the existing LangGraph Multi-Agent Orchestrator, Step 4 Hybrid Catalog Search, Step 5 Deterministic Checkout Guardrails, and PostgreSQL persistence.

## 1. High-Level Architecture

```mermaid
flowchart TD
    UI["Next.js Chat UI (Voice Mic + 9 Languages + Image Upload)"]
    API["FastAPI Voice & Multimodal Router (/api/v1/voice/* & /api/v1/multimodal/*)"]
    SEC["Media Security Gate (Magic Bytes, Size/Duration Caps, EXIF Stripping, Rate Limit)"]
    CONSENT["DPDP VOICE_PROCESSING Consent & Session Ownership Check"]
    ASR["SpeechToTextProvider (Sarvam / Bhashini / LocalDemo Fallback)"]
    NLP["Indic Language Detector & Code-Mix Normalizer (9 Languages)"]
    VIS["ImageUnderstandingProvider (LiteLLM Vision / LocalDemo Fallback)"]
    LG["LangGraph Supervisor & Specialized Shopping Agents"]
    HYBRID["Step 4 Hybrid Catalog Search (PostgreSQL FTS + pgvector)"]
    TTS["TextToSpeechProvider (Sarvam / Bhashini / LocalDemo + Text-Only Fallback)"]
    DB["PostgreSQL (voice_session_metadata, multimodal_media_records, user_consents)"]

    UI -->|"Audio / WS / Image"| API
    API --> SEC --> CONSENT
    CONSENT -->|"Audio"| ASR --> NLP --> LG
    CONSENT -->|"Image"| VIS --> HYBRID
    LG --> HYBRID
    LG --> TTS --> UI
    API --> DB
```

## 2. Supported Indic Languages (9)

| Code | Locale | Name | Native Name | Script | Code-Mix Handling |
|---|---|---|---|---|---|
| `en` | `en-IN` | English | English | Latin | Standard Indian English commerce terms |
| `hi` | `hi-IN` | Hindi | हिन्दी | Devanagari | Full Devanagari + price/size postposition normalization |
| `hinglish` | `hi-Latn-IN` | Hinglish | Hinglish | Latin | Romanized Hindi + English commerce code-mixing |
| `mr` | `mr-IN` | Marathi | मराठी | Devanagari | Marathi lexical cues + Devanagari script |
| `ta` | `ta-IN` | Tamil | தமிழ் | Tamil | Tamil script detection + commerce phrase normalization |
| `te` | `te-IN` | Telugu | తెలుగు | Telugu | Telugu script detection + commerce phrase normalization |
| `bn` | `bn-IN` | Bengali | বাংলা | Bengali | Bengali script detection + commerce phrase normalization |
| `gu` | `gu-IN` | Gujarati | ગુજરાતી | Gujarati | Gujarati script detection + commerce phrase normalization |
| `kn` | `kn-IN` | Kannada | ಕನ್ನಡ | Kannada | Kannada script detection + commerce phrase normalization |

### Entity Preservation Rules
- Original user utterances are always preserved verbatim in `original_transcript`.
- Product names, brand names (e.g., `Nike`, `Adidas`, `StridePro`, `boAt`, `Prestige`), sizes (`UK 9`, `size 9`), INR prices (`₹2,500`), and merchant names are preserved unmodified during normalization and never translated unnecessarily.
- Mid-session language switching (e.g., `hi` → `hinglish`) updates `voice_session_metadata.selected_language` while preserving the same `session_id` and conversation context.

## 3. Database Additions (Additive Only)

Alembic migration `27dba759c2bd_add_voice_and_multimodal_tables.py` adds two lightweight metadata tables without modifying any Steps 1–7 tables:

- `voice_session_metadata`: Tracks per-session `selected_language`, `detected_language`, `lifecycle_state`, `asr_provider`, `tts_provider`, `tts_voice_id`, `barge_in_count`, `fallback_count`, `consent_verified`, and `last_turn_timings_json`.
- `multimodal_media_records`: Short-lived audit metadata for audio/image processing (`media_type`, `mime_type`, `byte_size`, `duration_seconds`, `width_px`, `height_px`, `exif_stripped`, `raw_persisted=False`, `retention_status`, `retention_expires_at`, `deleted_at`). Raw media binaries are never persisted indefinitely.

## 4. API Surface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/voice/providers` | Active/configured ASR, TTS, and Vision adapters plus upload limits |
| `GET` | `/api/v1/voice/languages` | All 9 supported Indic languages with Sarvam/Bhashini codes |
| `GET` | `/api/v1/voice/metrics` | p50/p95/p99 latency percentiles, language counts, provider errors, fallback counts |
| `POST` | `/api/v1/voice/consent` | Grant or revoke DPDP `VOICE_PROCESSING` consent |
| `POST` | `/api/v1/voice/transcribe` | Standalone audio transcription (multipart or JSON base64) |
| `POST` | `/api/v1/voice/synthesize` | Standalone speech synthesis with graceful text-only fallback |
| `POST` | `/api/v1/voice/turn` | End-to-end voice turn: ASR → Indic NLP → LangGraph → TTS |
| `POST` | `/api/v1/voice/sessions/{session_id}/interrupt` | Barge-in speech interruption / turn cancellation |
| `WS` | `/api/v1/voice/stream` | Chunked WebSocket voice lifecycle (`start`, `audio_chunk`, `interrupt`, `end`) |
| `POST` | `/api/v1/multimodal/visual-search` | EXIF-stripped image attribute extraction + Step 4 hybrid catalog search |
| `GET` | `/api/v1/multimodal/media` | Short-lived media metadata & retention audit log for a user |
| `POST` | `/api/v1/multimodal/retention/purge` | Purge expired (or user-scoped) multimodal media metadata |

## 5. Safety & Commerce Guardrails

- **No Autonomous Purchases**: Voice transcripts and visual matches route strictly through the existing LangGraph agents and Step 5 deterministic checkout guardrails. Spoken requests such as *"confirm my checkout and pay now"* cannot bypass explicit user checkout confirmation (`explicit_user_confirmation=True`, `confirmation_actor="USER"`).
- **Read-Only MCP Visual Tools**: `extract_visual_attributes` and `visual_product_search` are registered with `mutating=False` (bringing the total MCP registry to 37 tools).
- **Honest Latency & Simulation Disclosure**: The RFP target is `< 500 ms` voice turnaround. Local demo measurements reflect deterministic in-process adapters (`local_demo`) and **must not** be interpreted as production neural Sarvam/Bhashini latency SLA proof.
