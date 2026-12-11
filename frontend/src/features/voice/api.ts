import { apiFetch } from "@/lib/api-client";
import type {
  IndicLanguageCode,
  VisualSearchResponse,
  VoiceLanguageInfo,
  VoiceProvidersResponse,
  VoiceTurnResponse,
} from "@/types/api";

export async function fetchVoiceProviders(): Promise<VoiceProvidersResponse> {
  return apiFetch<VoiceProvidersResponse>("/api/v1/voice/providers");
}

export async function fetchVoiceLanguages(): Promise<VoiceLanguageInfo[]> {
  return apiFetch<VoiceLanguageInfo[]>("/api/v1/voice/languages");
}

export async function setVoiceConsent(payload: {
  user_id: string;
  granted: boolean;
  source_channel?: string;
}): Promise<{ user_id: string; consent_type: string; granted: boolean }> {
  return apiFetch("/api/v1/voice/consent", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function submitVoiceTurn(payload: {
  user_id: string;
  session_id: string;
  audio_base64?: string;
  mime_type?: string;
  duration_seconds?: number;
  language: IndicLanguageCode;
  demo_utterance?: string;
  require_tts?: boolean;
  simulate_tts_failure?: boolean;
}): Promise<VoiceTurnResponse> {
  return apiFetch<VoiceTurnResponse>("/api/v1/voice/turn", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function interruptVoiceSession(
  sessionId: string,
  payload: { user_id: string; reason?: string }
): Promise<{ session_id: string; state: string; interrupted: boolean }> {
  return apiFetch(`/api/v1/voice/sessions/${sessionId}/interrupt`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function runVisualProductSearch(payload: {
  user_id: string;
  session_id?: string;
  image_base64: string;
  mime_type: string;
  filename?: string;
  user_hint?: string;
  limit?: number;
}): Promise<VisualSearchResponse> {
  return apiFetch<VisualSearchResponse>("/api/v1/multimodal/visual-search", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
