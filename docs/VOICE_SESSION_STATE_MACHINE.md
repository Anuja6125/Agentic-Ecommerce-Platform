# Voice Session State Machine & Interaction Lifecycle

This document describes the deterministic voice lifecycle enforced across both the FastAPI backend (`voice_session_metadata`) and the Next.js chat interface.

## 1. State Machine Diagram

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> PERMISSION_DENIED : Mic blocked or DPDP consent missing
    PERMISSION_DENIED --> IDLE : User grants consent / retries

    IDLE --> LISTENING : Push-to-talk started
    LISTENING --> CANCELLED : User cancels or barge-in interrupt
    LISTENING --> TRANSCRIBING : Push-to-talk stopped / audio uploaded

    TRANSCRIBING --> TRANSCRIPTION_FAILED : Invalid audio or ASR provider error (no fallback)
    TRANSCRIBING --> PROCESSING : Transcript + Indic normalization succeeded

    PROCESSING --> PROCESSING_FAILED : LangGraph or DB error
    PROCESSING --> SPEAKING : TTS audio synthesized
    PROCESSING --> SPEECH_GENERATION_FAILED : TTS failed (text-only fallback returned)

    SPEAKING --> CANCELLED : Barge-in (new recording or Stop Speaking clicked)
    SPEAKING --> IDLE : Playback finished

    TRANSCRIPTION_FAILED --> IDLE : Ready for retry
    PROCESSING_FAILED --> IDLE : Ready for retry
    SPEECH_GENERATION_FAILED --> IDLE : Text-only response displayed
    CANCELLED --> IDLE : Buffer cleared, session ready
```

## 2. State Definitions

| State | Meaning | Recovery Action |
|---|---|---|
| `IDLE` | Session is ready for text, voice, or image input | Start recording or send text |
| `LISTENING` | Push-to-talk microphone capture active (no background recording) | Stop recording or cancel |
| `TRANSCRIBING` | Audio validated and submitted to ASR adapter | Wait or cancel |
| `PROCESSING` | Indic NLP normalization and LangGraph agent execution running | Wait or cancel |
| `SPEAKING` | Assistant audio playing in browser | Complete playback or trigger barge-in interrupt |
| `PERMISSION_DENIED` | Browser microphone denied or DPDP `VOICE_PROCESSING` consent not granted | Grant consent or use text fallback |
| `TRANSCRIPTION_FAILED` | ASR failed without fallback or audio failed security validation | Retry recording or type query |
| `PROCESSING_FAILED` | Downstream orchestration error | Retry turn |
| `SPEECH_GENERATION_FAILED` | TTS failed; text response and product cards still delivered | Read text response (`text_only_fallback=True`) |
| `CANCELLED` | Active recording or assistant playback interrupted via barge-in | Immediately transitions back to `IDLE` |

## 3. Barge-In & Interruption Protocol

- **REST Endpoint**: `POST /api/v1/voice/sessions/{session_id}/interrupt`
  - Verifies session ownership (`user_id` matches `ConversationSession.user_id`).
  - Increments `voice_session_metadata.barge_in_count` and sets `lifecycle_state = "CANCELLED"`.
- **WebSocket Endpoint**: `WS /api/v1/voice/stream`
  - Supports events: `{"type": "start"}`, `{"type": "audio_chunk", "chunk_base64": "..."}`, `{"type": "interrupt", "reason": "..."}`, and `{"type": "end"}`.
  - Receiving `interrupt` or `cancel` immediately clears the audio buffer, emits `{"event": "interrupted", "state": "CANCELLED"}`, and resets to `IDLE`.
- **Frontend UI (`commerce-workspace-shell.tsx`)**:
  - Starting a new push-to-talk recording while assistant audio is playing immediately pauses the `<audio>` element, calls `interruptVoiceSession()`, and transitions directly into `LISTENING`.

## 4. Session Ownership & Mid-Session Language Switching

- Every voice session binds to the `ConversationSession.user_id` created on the first turn.
- If a different `user_id` attempts to submit audio or interrupt an existing `session_id`, the backend returns HTTP `403 VOICE_SESSION_OWNERSHIP_DENIED`.
- Switching language (e.g., `hi` → `hinglish`) within the same `session_id` updates `voice_session_metadata.selected_language` and `ConversationSession.language` without resetting conversation memory or cart state.
