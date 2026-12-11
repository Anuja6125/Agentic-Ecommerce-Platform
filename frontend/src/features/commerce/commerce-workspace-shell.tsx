"use client";

import {
  AlertCircle,
  Bot,
  Camera,
  Loader2,
  Mic,
  MicOff,
  RotateCcw,
  Send,
  ShoppingCart,
  Sparkles,
  Square,
  Star,
  User,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  addProductToCart,
  fetchDemoUsers,
  fetchUserCart,
  sendAgentChatMessage,
} from "@/features/commerce/api";
import {
  fetchVoiceProviders,
  interruptVoiceSession,
  runVisualProductSearch,
  setVoiceConsent,
  submitVoiceTurn,
} from "@/features/voice/api";
import { ensureDemoLogin } from "@/lib/auth";
import { ApiError } from "@/lib/api-client";
import { useSessionStore } from "@/stores/session-store";
import type {
  AgentChatResponse,
  AgentProductOffer,
  CartSummary,
  DemoUserSummary,
  IndicLanguageCode,
  VisualSearchResponse,
  VoiceLifecycleState,
  VoiceProvidersResponse,
} from "@/types/api";

interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  response?: AgentChatResponse;
  visualSearch?: VisualSearchResponse;
  audioBase64?: string | null;
  audioMimeType?: string | null;
  voiceMeta?: {
    transcript?: string;
    detectedLanguage?: string;
    asrProvider?: string;
    ttsProvider?: string;
    simulated?: boolean;
    textOnlyFallback?: boolean;
    disclaimer?: string | null;
  };
}

const LANGUAGE_OPTIONS: Array<{ code: IndicLanguageCode; label: string }> = [
  { code: "en", label: "English (en-IN)" },
  { code: "hi", label: "Hindi — हिन्दी (hi-IN)" },
  { code: "hinglish", label: "Hinglish (Code-Mixed)" },
  { code: "mr", label: "Marathi — मराठी (mr-IN)" },
  { code: "ta", label: "Tamil — தமிழ் (ta-IN)" },
  { code: "te", label: "Telugu — తెలుగు (te-IN)" },
  { code: "bn", label: "Bengali — বাংলা (bn-IN)" },
  { code: "gu", label: "Gujarati — ગુજરાતી (gu-IN)" },
  { code: "kn", label: "Kannada — ಕನ್ನಡ (kn-IN)" },
];

const SAMPLE_PROMPTS = [
  "I need running shoes under ₹2,500, size 9",
  "मुझे 2500 के नीचे रनिंग शूज चाहिए साइज 9",
  "Mujhe 2500 ke neeche running shoes chahiye size 9",
  "Compare Nike Pegasus and Puma Velocity",
  "Show my cart",
  "Track my latest order",
];

function generateUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function buildMinimalWavBase64(): string {
  const sampleRate = 8000;
  const numSamples = 1600;
  const buffer = new ArrayBuffer(44 + numSamples * 2);
  const view = new DataView(buffer);
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i += 1) {
      view.setUint8(off + i, s.charCodeAt(i));
    }
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + numSamples * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, numSamples * 2, true);
  let bin = "";
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < bytes.length; i += 1) {
    bin += String.fromCharCode(bytes[i] ?? 0);
  }
  return btoa(bin);
}

export function CommerceWorkspaceShell() {
  const { sessionId, setSessionId, pendingAiPrompt, setPendingAiPrompt } =
    useSessionStore();
  const [users, setUsers] = useState<DemoUserSummary[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string>("");
  const [language, setLanguage] = useState<IndicLanguageCode>("en");
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [cart, setCart] = useState<CartSummary | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [addingVariantId, setAddingVariantId] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Step 8: Voice & Multimodal State
  const [voiceProviders, setVoiceProviders] =
    useState<VoiceProvidersResponse | null>(null);
  const [voiceConsentGranted, setVoiceConsentGranted] = useState<boolean>(false);
  const [voiceState, setVoiceState] = useState<VoiceLifecycleState>("IDLE");
  const [liveTranscript, setLiveTranscript] = useState<string>("");
  const [pendingImage, setPendingImage] = useState<{
    dataUrl: string;
    base64: string;
    mimeType: string;
    filename: string;
  } | null>(null);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!sessionId) {
      setSessionId(generateUuid());
    }
  }, [sessionId, setSessionId]);

  useEffect(() => {
    if (pendingAiPrompt) {
      setInput(pendingAiPrompt);
      setPendingAiPrompt(null);
    }
  }, [pendingAiPrompt, setPendingAiPrompt]);

  useEffect(() => {
    fetchVoiceProviders()
      .then((info) => setVoiceProviders(info))
      .catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;
    fetchDemoUsers()
      .then((fetched) => {
        if (!active) return;
        setUsers(fetched);
        const firstUser = fetched[0];
        if (firstUser && !selectedUserId) {
          setSelectedUserId(firstUser.id);
        }
      })
      .catch((err) => {
        if (!active) return;
        setErrorMessage(
          err instanceof Error
            ? `Unable to load shoppers from backend: ${err.message}`
            : "Unable to load shoppers from backend."
        );
      });
    return () => {
      active = false;
    };
  }, [selectedUserId]);

  useEffect(() => {
    if (!selectedUserId) return;
    let active = true;
    void ensureDemoLogin(selectedUserId).then(() => {
      if (!active) return;
      fetchUserCart(selectedUserId)
        .then((c) => {
          if (active) setCart(c);
        })
        .catch(() => {
          if (active) setCart(null);
        });
    });
    return () => {
      active = false;
    };
  }, [selectedUserId]);

  const activeSessionId = sessionId ?? generateUuid();
  const selectedUser = users.find((u) => u.id === selectedUserId) ?? null;

  function stopAssistantSpeech(notifyBackend = false) {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    if (notifyBackend && selectedUserId && voiceState === "SPEAKING") {
      void interruptVoiceSession(activeSessionId, {
        user_id: selectedUserId,
        reason: "barge_in_user_interrupted",
      }).catch(() => {});
    }
    if (voiceState === "SPEAKING") {
      setVoiceState("IDLE");
    }
  }

  function playAssistantAudio(
    audioBase64: string | null | undefined,
    mimeType: string | null | undefined
  ) {
    stopAssistantSpeech(false);
    if (!audioBase64 || !mimeType) return;
    try {
      const audio = new Audio(`data:${mimeType};base64,${audioBase64}`);
      audioRef.current = audio;
      setVoiceState("SPEAKING");
      audio.onended = () => setVoiceState("IDLE");
      audio.onerror = () => setVoiceState("IDLE");
      void audio.play().catch(() => setVoiceState("IDLE"));
    } catch {
      setVoiceState("IDLE");
    }
  }

  async function handleToggleVoiceConsent(nextGranted: boolean) {
    if (!selectedUserId) return;
    setErrorMessage(null);
    try {
      await setVoiceConsent({
        user_id: selectedUserId,
        granted: nextGranted,
        source_channel: "web",
      });
      setVoiceConsentGranted(nextGranted);
    } catch (err) {
      setErrorMessage(
        err instanceof Error ? err.message : "Failed to update microphone consent."
      );
    }
  }

  async function handleStartListening() {
    if (!selectedUserId) return;
    if (!voiceConsentGranted) {
      setErrorMessage(
        "Explicit microphone & voice processing consent is required before recording."
      );
      return;
    }
    // Barge-in: stop ongoing assistant speech immediately
    stopAssistantSpeech(true);
    setErrorMessage(null);
    setLiveTranscript("");

    if (
      typeof navigator !== "undefined" &&
      navigator.mediaDevices &&
      typeof navigator.mediaDevices.getUserMedia === "function" &&
      typeof MediaRecorder !== "undefined"
    ) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        audioChunksRef.current = [];
        const recorder = new MediaRecorder(stream);
        mediaRecorderRef.current = recorder;
        recorder.ondataavailable = (ev) => {
          if (ev.data.size > 0) audioChunksRef.current.push(ev.data);
        };
        recorder.start();
        setVoiceState("LISTENING");
        return;
      } catch {
        setVoiceState("PERMISSION_DENIED");
        setErrorMessage(
          "Microphone permission denied or unavailable. You can still submit a simulated voice turn or use text chat."
        );
        return;
      }
    }

    // Fallback when browser MediaRecorder is unavailable (still push-to-talk, never background)
    setVoiceState("LISTENING");
  }

  async function handleStopAndSendVoice() {
    if (!selectedUserId) return;
    const ensuredSession = sessionId ?? generateUuid();
    if (!sessionId) setSessionId(ensuredSession);

    setVoiceState("TRANSCRIBING");
    setIsSending(true);
    setErrorMessage(null);

    try {
      let audioBase64 = buildMinimalWavBase64();
      let mimeType = "audio/wav";

      const recorder = mediaRecorderRef.current;
      if (recorder && recorder.state !== "inactive") {
        await new Promise<void>((resolve) => {
          recorder.onstop = () => resolve();
          recorder.stop();
          recorder.stream.getTracks().forEach((t) => t.stop());
        });
        mediaRecorderRef.current = null;
        if (audioChunksRef.current.length > 0) {
          const blob = new Blob(audioChunksRef.current, {
            type: recorder.mimeType || "audio/webm",
          });
          if (blob.size > 0 && blob.type.startsWith("audio/")) {
            mimeType = blob.type.split(";")[0] ?? "audio/webm";
            const dataUrl = await new Promise<string>((resolve) => {
              const reader = new FileReader();
              reader.onloadend = () => resolve(String(reader.result || ""));
              reader.readAsDataURL(blob);
            });
            const split = dataUrl.split(",")[1];
            if (split) audioBase64 = split;
          }
        }
      }

      setVoiceState("PROCESSING");
      const turn = await submitVoiceTurn({
        user_id: selectedUserId,
        session_id: ensuredSession,
        audio_base64: audioBase64,
        mime_type: mimeType,
        language,
        demo_utterance: input.trim() || undefined,
        require_tts: true,
      });

      setLiveTranscript(turn.original_transcript);
      setInput("");
      setMessages((prev) => [
        ...prev,
        {
          id: generateUuid(),
          role: "user",
          content: `🎤 ${turn.original_transcript}`,
        },
        {
          id: turn.chat_response.execution_id,
          role: "assistant",
          content: turn.chat_response.message,
          response: turn.chat_response,
          audioBase64: turn.audio_base64,
          audioMimeType: turn.audio_mime_type,
          voiceMeta: {
            transcript: turn.original_transcript,
            detectedLanguage: turn.detected_language,
            asrProvider: turn.asr_provider,
            ttsProvider: turn.tts_provider,
            simulated: turn.asr_simulated || turn.tts_simulated,
            textOnlyFallback: turn.text_only_fallback,
            disclaimer: turn.disclaimer,
          },
        },
      ]);

      if (turn.chat_response.cart) {
        setCart(turn.chat_response.cart);
      }

      if (turn.audio_base64 && turn.audio_mime_type && !turn.text_only_fallback) {
        playAssistantAudio(turn.audio_base64, turn.audio_mime_type);
      } else {
        setVoiceState(turn.text_only_fallback ? "SPEECH_GENERATION_FAILED" : "IDLE");
      }
    } catch (err) {
      setVoiceState("TRANSCRIPTION_FAILED");
      if (err instanceof ApiError) {
        const p = err.payload as { message?: string } | null;
        setErrorMessage(p?.message ?? err.message);
      } else {
        setErrorMessage(
          err instanceof Error ? err.message : "Voice turn failed."
        );
      }
    } finally {
      setIsSending(false);
    }
  }

  function handleCancelVoice() {
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
      recorder.stream.getTracks().forEach((t) => t.stop());
      mediaRecorderRef.current = null;
    }
    stopAssistantSpeech(true);
    setVoiceState("CANCELLED");
  }

  function handleImageSelect(file: File | null) {
    if (!file) return;
    setErrorMessage(null);
    const reader = new FileReader();
    reader.onloadend = () => {
      const dataUrl = String(reader.result || "");
      const b64 = dataUrl.split(",")[1] ?? "";
      setPendingImage({
        dataUrl,
        base64: b64,
        mimeType: file.type || "image/png",
        filename: file.name,
      });
    };
    reader.readAsDataURL(file);
  }

  async function handleVisualSearchSubmit() {
    if (!pendingImage || !selectedUserId || isSending) return;
    const ensuredSession = sessionId ?? generateUuid();
    if (!sessionId) setSessionId(ensuredSession);

    setIsSending(true);
    setErrorMessage(null);
    const imgCopy = pendingImage;
    const hintText = input.trim();
    setPendingImage(null);
    setInput("");

    setMessages((prev) => [
      ...prev,
      {
        id: generateUuid(),
        role: "user",
        content: `📷 Visual search: ${imgCopy.filename}${hintText ? ` — "${hintText}"` : ""}`,
      },
    ]);

    try {
      const vis = await runVisualProductSearch({
        user_id: selectedUserId,
        session_id: ensuredSession,
        image_base64: imgCopy.base64,
        mime_type: imgCopy.mimeType,
        filename: imgCopy.filename,
        user_hint: hintText || undefined,
        limit: 5,
      });

      setMessages((prev) => [
        ...prev,
        {
          id: vis.media_record_id,
          role: "assistant",
          content:
            `Visual discovery extracted category '${vis.extracted_attributes.category}'` +
            (vis.extracted_attributes.color
              ? `, color '${vis.extracted_attributes.color}'`
              : "") +
            (vis.extracted_attributes.brand
              ? `, brand '${vis.extracted_attributes.brand}'`
              : "") +
            ` (${vis.width_px}x${vis.height_px}, EXIF stripped). ` +
            `Found ${vis.total_matches} similar product(s) from the live catalog.\n\n${vis.similarity_notice}`,
          visualSearch: vis,
        },
      ]);
    } catch (err) {
      if (err instanceof ApiError) {
        const p = err.payload as { message?: string } | null;
        setErrorMessage(p?.message ?? err.message);
      } else {
        setErrorMessage(
          err instanceof Error ? err.message : "Visual product search failed."
        );
      }
    } finally {
      setIsSending(false);
    }
  }

  async function handleSend(textOverride?: string) {
    if (pendingImage && !textOverride) {
      await handleVisualSearchSubmit();
      return;
    }
    const trimmed = (textOverride ?? input).trim();
    if (!trimmed || isSending) return;
    if (!selectedUserId) {
      setErrorMessage("Please wait for demo shoppers to load before chatting.");
      return;
    }

    const ensuredSession = sessionId ?? generateUuid();
    if (!sessionId) setSessionId(ensuredSession);

    setErrorMessage(null);
    setInput("");
    setMessages((prev) => [
      ...prev,
      { id: generateUuid(), role: "user", content: trimmed },
    ]);
    setIsSending(true);

    try {
      const resp = await sendAgentChatMessage({
        user_id: selectedUserId,
        session_id: ensuredSession,
        message: trimmed,
        language,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: resp.execution_id,
          role: "assistant",
          content: resp.message,
          response: resp,
        },
      ]);
      if (resp.cart) {
        setCart(resp.cart);
      }
      if (resp.errors.length > 0) {
        setErrorMessage(resp.errors.join(" | "));
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMessage(
          `Backend error (${err.status}): ${JSON.stringify(err.payload)}`
        );
      } else {
        setErrorMessage(
          err instanceof Error ? err.message : "Failed to reach agent service."
        );
      }
    } finally {
      setIsSending(false);
    }
  }

  async function handleAddToCart(
    product: Pick<AgentProductOffer, "merchant_id" | "variant_id">
  ) {
    if (!selectedUserId || addingVariantId) return;
    setErrorMessage(null);
    setAddingVariantId(product.variant_id);
    try {
      const updatedCart = await addProductToCart({
        user_id: selectedUserId,
        merchant_id: product.merchant_id,
        product_variant_id: product.variant_id,
        quantity: 1,
      });
      setCart(updatedCart);
    } catch (err) {
      setErrorMessage(
        err instanceof Error
          ? `Could not add item to cart: ${err.message}`
          : "Could not add item to cart."
      );
    } finally {
      setAddingVariantId(null);
    }
  }

  function handleResetSession() {
    stopAssistantSpeech(false);
    setSessionId(generateUuid());
    setMessages([]);
    setLiveTranscript("");
    setPendingImage(null);
    setVoiceState("IDLE");
    setErrorMessage(null);
  }

  return (
    <Card>
      <CardHeader className="space-y-3 border-b">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="h-5 w-5 text-primary" />
            <CardTitle className="text-lg">
              AI Shopping Assistant (Voice, Indic &amp; Visual Discovery)
            </CardTitle>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="gap-1">
              <ShoppingCart className="h-3.5 w-3.5" />
              Cart:{" "}
              {cart
                ? `${cart.items.length} item(s) · ₹${cart.total_amount}`
                : "0 items"}
            </Badge>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleResetSession}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              New Chat
            </Button>
          </div>
        </div>
        <CardDescription>
          Multilingual Indic voice (9 languages), visual product discovery with
          EXIF stripping, and LangGraph shopping agents backed by PostgreSQL.
        </CardDescription>

        {/* Provider & Simulator Disclosure */}
        {voiceProviders &&
          (voiceProviders.asr_simulated ||
            voiceProviders.tts_simulated ||
            voiceProviders.vision_simulated) && (
            <div className="rounded-md border bg-amber-50/80 px-3 py-1.5 text-[11px] text-amber-900">
              <strong>Local Multimodal Simulator Active:</strong> ASR (
              {voiceProviders.active_asr_provider}), TTS (
              {voiceProviders.active_tts_provider}), Vision (
              {voiceProviders.active_vision_provider}). Configure Sarvam AI,
              Bhashini, or Vision LLM credentials in backend env for live
              providers.
            </div>
          )}

        <div className="flex flex-wrap items-center gap-3 pt-1 text-xs">
          <label className="flex items-center gap-2">
            <span className="font-medium text-muted-foreground">Shopper:</span>
            <select
              aria-label="Active demo shopper"
              value={selectedUserId}
              onChange={(e) => setSelectedUserId(e.target.value)}
              className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
            >
              {users.length === 0 ? (
                <option value="">Loading shoppers...</option>
              ) : (
                users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.full_name} ({u.email})
                  </option>
                ))
              )}
            </select>
          </label>

          <label className="flex items-center gap-2">
            <span className="font-medium text-muted-foreground">Language:</span>
            <select
              aria-label="Chat language"
              value={language}
              onChange={(e) => setLanguage(e.target.value as IndicLanguageCode)}
              className="rounded-md border bg-background px-2 py-1.5 text-xs"
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-1.5 rounded-md border bg-muted/30 px-2.5 py-1 text-[11px]">
            <input
              type="checkbox"
              checked={voiceConsentGranted}
              onChange={(e) => void handleToggleVoiceConsent(e.target.checked)}
            />
            <span>Voice Mic Consent (DPDP)</span>
          </label>

          {selectedUser?.preferences?.shoe_size && (
            <Badge variant="secondary">
              Saved Size: {selectedUser.preferences.shoe_size}
            </Badge>
          )}
          <span className="ml-auto font-mono text-[11px] text-muted-foreground">
            Session: {activeSessionId.slice(0, 8)} · Voice: {voiceState}
          </span>
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-4">
        {/* Quick Prompt Suggestions */}
        <div className="flex flex-wrap gap-2">
          {SAMPLE_PROMPTS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              disabled={isSending || !selectedUserId}
              onClick={() => void handleSend(prompt)}
              className="rounded-full border bg-muted/40 px-3 py-1 text-xs transition hover:bg-muted disabled:opacity-50"
            >
              {prompt}
            </button>
          ))}
        </div>

        {/* Voice Recording / Waveform / Interruption Strip */}
        {(voiceState === "LISTENING" ||
          voiceState === "TRANSCRIBING" ||
          voiceState === "PROCESSING" ||
          voiceState === "SPEAKING") && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-xs">
            <div className="flex items-center gap-2">
              {voiceState === "LISTENING" ? (
                <div
                  className="flex items-end gap-0.5 h-4"
                  aria-label="Recording waveform"
                >
                  <span className="w-1 h-2 animate-pulse rounded bg-primary" />
                  <span className="w-1 h-4 animate-pulse rounded bg-primary" />
                  <span className="w-1 h-3 animate-pulse rounded bg-primary" />
                  <span className="w-1 h-4 animate-pulse rounded bg-primary" />
                </div>
              ) : (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
              )}
              <span className="font-medium">
                Voice Pipeline: {voiceState}
                {liveTranscript ? ` — "${liveTranscript}"` : ""}
              </span>
            </div>
            <div className="flex items-center gap-2">
              {voiceState === "LISTENING" && (
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void handleStopAndSendVoice()}
                >
                  <Square className="mr-1 h-3 w-3" />
                  Stop &amp; Send
                </Button>
              )}
              {voiceState === "SPEAKING" && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => stopAssistantSpeech(true)}
                >
                  <VolumeX className="mr-1 h-3.5 w-3.5" />
                  Stop Speaking (Interrupt)
                </Button>
              )}
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={handleCancelVoice}
              >
                Cancel
              </Button>
            </div>
          </div>
        )}

        {/* Error Alert */}
        {errorMessage && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{errorMessage}</span>
          </div>
        )}

        {/* Conversation History */}
        <div className="max-h-[520px] space-y-4 overflow-y-auto rounded-lg border bg-muted/20 p-4">
          {messages.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              Type or speak in English, Hindi, Hinglish, or regional Indian
              languages — or upload a product photo for visual discovery.
            </div>
          ) : (
            messages.map((turn) => (
              <div
                key={turn.id}
                className={`flex flex-col gap-2 ${
                  turn.role === "user" ? "items-end" : "items-start"
                }`}
              >
                <div
                  className={`max-w-[90%] rounded-lg px-3.5 py-2.5 text-sm ${
                    turn.role === "user"
                      ? "bg-primary text-primary-foreground"
                      : "border bg-background shadow-sm"
                  }`}
                >
                  <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[11px] opacity-80">
                    {turn.role === "user" ? (
                      <>
                        <User className="h-3 w-3" />
                        <span>You</span>
                      </>
                    ) : (
                      <>
                        <Bot className="h-3 w-3" />
                        <span className="font-semibold">
                          {turn.visualSearch
                            ? "visual_discovery"
                            : (turn.response?.agent ?? "assistant")}
                        </span>
                        {turn.response?.intent && (
                          <Badge variant="secondary" className="text-[10px]">
                            {turn.response.intent}
                          </Badge>
                        )}
                        {turn.voiceMeta?.detectedLanguage && (
                          <Badge variant="outline" className="text-[10px]">
                            Lang: {turn.voiceMeta.detectedLanguage}
                          </Badge>
                        )}
                        {(turn.voiceMeta?.simulated ||
                          turn.visualSearch?.simulated) && (
                          <Badge variant="secondary" className="text-[10px]">
                            Simulated
                          </Badge>
                        )}
                        {turn.audioBase64 && turn.audioMimeType && (
                          <button
                            type="button"
                            onClick={() =>
                              playAssistantAudio(
                                turn.audioBase64,
                                turn.audioMimeType
                              )
                            }
                            className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] hover:bg-muted"
                          >
                            <Volume2 className="h-3 w-3" />
                            Play Audio
                          </button>
                        )}
                      </>
                    )}
                  </div>
                  <p className="whitespace-pre-line leading-relaxed">
                    {turn.content}
                  </p>
                </div>

                {/* Standard Agent Product Cards */}
                {turn.response && turn.response.products.length > 0 && (
                  <div className="grid w-full gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {turn.response.products.map((product) => (
                      <div
                        key={`${product.variant_id}-${product.merchant_id}`}
                        className="flex flex-col justify-between rounded-lg border bg-card p-3 shadow-sm"
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <Badge variant="secondary" className="text-[10px]">
                              {product.brand}
                            </Badge>
                            <span className="flex items-center gap-0.5 text-xs font-medium text-amber-600">
                              <Star className="h-3 w-3 fill-current" />
                              {product.average_rating}
                            </span>
                          </div>
                          <h4 className="line-clamp-2 text-sm font-semibold">
                            {product.name}
                          </h4>
                          <p className="text-xs text-muted-foreground">
                            {product.variant_name} · SKU {product.sku}
                          </p>
                          <div className="flex items-baseline gap-2 pt-1">
                            <span className="text-base font-bold">
                              ₹{product.selling_price}
                            </span>
                            <span className="text-xs text-muted-foreground line-through">
                              ₹{product.mrp}
                            </span>
                            <span className="text-xs font-medium text-emerald-600">
                              {product.discount_pct}% off
                            </span>
                          </div>
                          <p className="text-[11px] text-muted-foreground">
                            Seller: {product.merchant_name} (
                            {product.available_quantity} in stock)
                          </p>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          className="mt-3 w-full"
                          disabled={addingVariantId === product.variant_id}
                          onClick={() => void handleAddToCart(product)}
                        >
                          {addingVariantId === product.variant_id ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <ShoppingCart className="h-3.5 w-3.5" />
                          )}
                          Add to Cart
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                {/* Visual Search Product Cards */}
                {turn.visualSearch && turn.visualSearch.products.length > 0 && (
                  <div className="grid w-full gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {turn.visualSearch.products.map((item) => (
                      <div
                        key={`${item.variant_id}-${item.merchant_id}`}
                        className="flex flex-col justify-between rounded-lg border bg-card p-3 shadow-sm"
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <Badge variant="secondary" className="text-[10px]">
                              {item.brand}
                            </Badge>
                            <Badge variant="outline" className="text-[10px]">
                              Match {Math.round(item.match_confidence * 100)}%
                            </Badge>
                          </div>
                          <h4 className="line-clamp-2 text-sm font-semibold">
                            {item.name}
                          </h4>
                          <p className="text-xs text-muted-foreground">
                            {item.variant_name} · ₹{item.selling_price} (MRP ₹
                            {item.mrp})
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            {item.match_explanation}
                          </p>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          className="mt-3 w-full"
                          disabled={addingVariantId === item.variant_id}
                          onClick={() =>
                            void handleAddToCart({
                              merchant_id: item.merchant_id,
                              variant_id: item.variant_id,
                            })
                          }
                        >
                          <ShoppingCart className="h-3.5 w-3.5" />
                          Add to Cart
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                {/* Comparison Matrix */}
                {turn.response?.comparison && (
                  <div className="grid w-full gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {turn.response.comparison.items.map((item) => (
                      <div
                        key={item.product_id}
                        className="rounded-lg border bg-card p-3 text-xs shadow-sm"
                      >
                        <div className="flex items-center justify-between gap-1">
                          <span className="font-semibold">{item.name}</span>
                          <Badge variant="outline">
                            ₹{item.best_price_inr}
                          </Badge>
                        </div>
                        <p className="mt-1 text-muted-foreground">
                          {item.brand} · {item.average_rating}★ (
                          {item.review_count} reviews)
                        </p>
                        <div className="mt-2 space-y-1">
                          <p className="font-medium text-emerald-700">Pros:</p>
                          <ul className="list-disc pl-4 text-muted-foreground">
                            {item.pros.slice(0, 3).map((pro) => (
                              <li key={pro}>{pro}</li>
                            ))}
                          </ul>
                          <p className="pt-1 font-medium text-amber-700">
                            Cons:
                          </p>
                          <ul className="list-disc pl-4 text-muted-foreground">
                            {item.cons.slice(0, 2).map((con) => (
                              <li key={con}>{con}</li>
                            ))}
                          </ul>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))
          )}

          {isSending && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Supervisor &amp; multimodal discovery executing...</span>
            </div>
          )}
        </div>

        {/* Pending Image Preview before Visual Search Submission */}
        {pendingImage && (
          <div className="flex items-center justify-between rounded-lg border bg-muted/30 p-2.5 text-xs">
            <div className="flex items-center gap-3">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={pendingImage.dataUrl}
                alt={pendingImage.filename}
                className="h-12 w-12 rounded border object-cover"
              />
              <div>
                <p className="font-semibold">{pendingImage.filename}</p>
                <p className="text-[11px] text-muted-foreground">
                  EXIF metadata will be stripped automatically before visual
                  attribute extraction.
                </p>
              </div>
            </div>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label="Remove uploaded image"
              onClick={() => setPendingImage(null)}
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        )}

        {/* Chat + Voice + Image Input Bar */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSend();
          }}
          className="flex flex-wrap gap-2"
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            onChange={(e) => {
              handleImageSelect(e.target.files?.[0] ?? null);
              e.target.value = "";
            }}
          />
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label="Upload product image"
            disabled={isSending || !selectedUserId}
            onClick={() => fileInputRef.current?.click()}
          >
            <Camera className="h-4 w-4" />
          </Button>
          <Button
            type="button"
            variant={voiceState === "LISTENING" ? "default" : "outline"}
            size="sm"
            aria-label={
              voiceState === "LISTENING"
                ? "Stop voice recording"
                : "Start push-to-talk voice recording"
            }
            disabled={isSending || !selectedUserId}
            onClick={() => {
              if (voiceState === "LISTENING") {
                void handleStopAndSendVoice();
              } else {
                void handleStartListening();
              }
            }}
          >
            {voiceState === "LISTENING" ? (
              <MicOff className="h-4 w-4" />
            ) : (
              <Mic className="h-4 w-4" />
            )}
          </Button>
          <input
            type="text"
            aria-label="Shopping chat message"
            placeholder={
              pendingImage
                ? "Optional hint (e.g. 'black running shoes under 3000') then click Send"
                : "Ask in English, Hindi, Hinglish, or regional language..."
            }
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={isSending}
            className="flex-1 min-w-[200px] rounded-md border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
          />
          <Button
            type="submit"
            disabled={
              isSending || (!input.trim() && !pendingImage) || !selectedUserId
            }
          >
            {isSending ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Send className="h-4 w-4" />
            )}
            {pendingImage ? "Visual Search" : "Send"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
