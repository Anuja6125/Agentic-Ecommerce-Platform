# Voice & Multimodal Privacy, Consent & Retention

This document specifies the DPDP-aligned privacy controls, consent enforcement, ephemeral media handling, and retention purging enforced across Step 08.

## 1. Explicit Microphone & Voice Processing Consent

- **DPDP Consent Type**: `VOICE_PROCESSING` stored in the existing `user_consents` table.
- **Enforcement**: Both `POST /api/v1/voice/transcribe` and `POST /api/v1/voice/turn` verify an active `granted=True` `VOICE_PROCESSING` consent record for `user_id` before processing audio. Missing or revoked consent returns HTTP `403 VOICE_CONSENT_REQUIRED`.
- **Frontend Safeguards**:
  - Push-to-talk only — **zero** background or always-on microphone recording.
  - Explicit UI consent toggle (`POST /api/v1/voice/consent`) must be enabled before browser `getUserMedia()` or server voice turns can execute.
  - Browser microphone denial transitions the voice UI cleanly to `PERMISSION_DENIED` with an immediate text-chat fallback.

## 2. Media Minimization & EXIF Stripping

- **No Raw Binary Storage**: Neither raw audio recordings nor uploaded shopping images are written to disk or persisted in PostgreSQL (`multimodal_media_records.raw_persisted` is strictly `False`).
- **Audio Ephemerality**: Audio bytes are validated in memory, passed to the configured ASR adapter, and discarded immediately (`retention_status = "EPHEMERAL_DISCARDED"`).
- **Image Sanitization**: All uploaded images have EXIF, GPS, camera serial numbers, XMP, IPTC, and text metadata chunks stripped in memory **before** any vision adapter inspects the image (`exif_stripped = True`).
- **No Biometrics / Face Recognition**: Vision prompts and strict Pydantic schemas (`VisualAttributes`, `extra="forbid"`) explicitly exclude face recognition and personal identifiers.

## 3. Short-Lived Retention & Purge Lifecycle

- Image processing metadata (`multimodal_media_records`) receives a configurable expiry (`VOICE_MEDIA_RETENTION_SECONDS`, default `3600` seconds / 1 hour).
- `GET /api/v1/multimodal/media?user_id=<UUID>` lets users or operators audit media metadata and retention state.
- `POST /api/v1/multimodal/retention/purge` (optional `user_id` scope for immediate deletion) transitions eligible records to `retention_status = "DELETED"`, records `deleted_at` in UTC, and wipes `extracted_payload_json = {}`.

## 4. Ownership, Rate Limiting & Commerce Safety

- **Session Ownership**: `ConversationSession.user_id` is checked on every voice turn and barge-in interrupt; cross-user session access is denied with HTTP `403 VOICE_SESSION_OWNERSHIP_DENIED`.
- **Rate Limiting**: Sliding-window per-user rate limiter (`VOICE_RATE_LIMIT_PER_MINUTE`, default 60 req/min) returns HTTP `429 VOICE_RATE_LIMIT_EXCEEDED` on abuse.
- **No Secret Leakage**: `SARVAM_API_KEY`, `BHASHINI_API_KEY`, and LLM API keys stay strictly server-side; `/api/v1/voice/providers` exposes only boolean availability flags.
- **Checkout Guardrail Integrity**: Voice transcripts and visual discoveries can never directly confirm orders, initiate payments, or bypass Step 5's `explicit_user_confirmation=True` + `confirmation_actor="USER"` check.
