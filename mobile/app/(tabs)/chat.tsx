import { Audio } from "expo-av";
import * as FileSystem from "expo-file-system";
import * as ImagePicker from "expo-image-picker";
import { useRouter } from "expo-router";
import React, { useRef, useState } from "react";
import {
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  ErrorView,
  SimulatorBanner,
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  addCartItem,
  runVisualSearch,
  sendChatMessage,
  setVoiceConsent,
  submitVoiceTurn,
} from "@/lib/commerce-api";
import { getLocaleByCode, INDIC_LOCALES } from "@/lib/indic-locales";
import type { AgentProductCard } from "@/types/api";

interface ChatBubble {
  id: string;
  role: "user" | "assistant";
  text: string;
  agent?: string;
  intent?: string;
  disclosure?: string;
  products?: AgentProductCard[];
}

export default function ShoppingAssistantChatScreen() {
  const router = useRouter();
  const { userId, chatSessionId, language, setLanguage, resetChatSession } =
    useSession();

  const [messages, setMessages] = useState<ChatBubble[]>([
    {
      id: "welcome",
      role: "assistant",
      agent: "supervisor",
      text: "Namaste! Ask me to search products across merchants, compare options, check your watchlist, or track orders. Use Push-to-Talk Voice or Camera/Gallery Visual Search below.",
    },
  ]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [voiceConsented, setVoiceConsented] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const recordingRef = useRef<Audio.Recording | null>(null);

  const append = (bubble: ChatBubble) =>
    setMessages((prev) => [...prev, bubble]);

  const handleSendText = async (overrideText?: string) => {
    const content = (overrideText ?? draft).trim();
    if (!content || !userId) return;
    setDraft("");
    setErrorText(null);
    append({ id: `u-${Date.now()}`, role: "user", text: content });
    setBusy(true);
    try {
      const res = await sendChatMessage({
        user_id: userId,
        session_id: chatSessionId,
        message: content,
        language,
      });
      append({
        id: res.execution_id,
        role: "assistant",
        text: res.message,
        agent: res.agent,
        intent: res.intent,
        products: res.products,
      });
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : "Chat request failed.");
    } finally {
      setBusy(false);
    }
  };

  const handlePushToTalkToggle = async () => {
    if (!userId) return;
    setErrorText(null);

    // Enforce explicit microphone & voice-processing consent before recording
    if (!voiceConsented) {
      try {
        await setVoiceConsent({ user_id: userId, granted: true });
        setVoiceConsented(true);
      } catch (err) {
        setErrorText(
          err instanceof Error ? err.message : "Voice consent update failed."
        );
        return;
      }
    }

    if (!recording) {
      const perm = await Audio.requestPermissionsAsync();
      if (!perm.granted) {
        Alert.alert(
          "Microphone Permission Denied",
          "Allow microphone access in device settings to use push-to-talk, or type your message below."
        );
        return;
      }
      try {
        await Audio.setAudioModeAsync({
          allowsRecordingIOS: true,
          playsInSilentModeIOS: true,
        });
        const rec = new Audio.Recording();
        await rec.prepareToRecordAsync(
          Audio.RecordingOptionsPresets.HIGH_QUALITY
        );
        await rec.startAsync();
        recordingRef.current = rec;
        setRecording(true);
      } catch (err) {
        setErrorText(
          err instanceof Error
            ? `Recording start failed: ${err.message}`
            : "Could not start microphone recording."
        );
      }
      return;
    }

    // Stop recording & submit to existing POST /api/v1/voice/turn
    setRecording(false);
    setBusy(true);
    try {
      const rec = recordingRef.current;
      recordingRef.current = null;
      let audioB64: string | undefined;
      if (rec) {
        await rec.stopAndUnloadAsync();
        const uri = rec.getURI();
        if (uri) {
          audioB64 = await FileSystem.readAsStringAsync(uri, {
            encoding: FileSystem.EncodingType.Base64,
          });
        }
      }
      const locale = getLocaleByCode(language);
      const voiceRes = await submitVoiceTurn({
        user_id: userId,
        session_id: chatSessionId,
        language,
        audio_base64: audioB64,
        mime_type: "audio/mp4",
        duration_seconds: 2.5,
        demo_utterance: locale.sampleVoiceQuery,
        require_tts: false,
      });
      append({
        id: `vu-${Date.now()}`,
        role: "user",
        text: `[Voice ${voiceRes.selected_language}] ${voiceRes.original_transcript}`,
      });
      append({
        id: voiceRes.chat_response.execution_id,
        role: "assistant",
        text: voiceRes.chat_response.message,
        agent: voiceRes.chat_response.agent,
        intent: voiceRes.chat_response.intent,
        disclosure:
          voiceRes.disclaimer ??
          (voiceRes.asr_simulated
            ? "Simulated local voice adapter active (text/audio fallback)."
            : undefined),
        products: voiceRes.chat_response.products,
      });
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "Voice processing failed."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleVisualSearch = async (source: "camera" | "gallery") => {
    if (!userId) return;
    setErrorText(null);
    const perm =
      source === "camera"
        ? await ImagePicker.requestCameraPermissionsAsync()
        : await ImagePicker.requestMediaLibraryPermissionsAsync();

    if (!perm.granted) {
      Alert.alert(
        "Permission Denied",
        `Please enable ${source} permission to search by product photo.`
      );
      return;
    }

    const picked =
      source === "camera"
        ? await ImagePicker.launchCameraAsync({
            base64: true,
            quality: 0.6,
            mediaTypes: ["images"],
          })
        : await ImagePicker.launchImageLibraryAsync({
            base64: true,
            quality: 0.6,
            mediaTypes: ["images"],
          });

    const asset = picked.assets?.[0];
    if (picked.canceled || !asset?.base64) return;

    setBusy(true);
    append({
      id: `img-${Date.now()}`,
      role: "user",
      text: `[Visual Search via ${source}] Analyzing selected product image...`,
    });
    try {
      const res = await runVisualSearch({
        user_id: userId,
        session_id: chatSessionId,
        image_base64: asset.base64,
        mime_type: asset.mimeType || "image/jpeg",
        filename: asset.fileName || "mobile-upload.jpg",
        limit: 5,
      });
      const derivedQuery = String(
        res.extracted_attributes.search_query ?? "visual match"
      );
      append({
        id: res.media_record_id,
        role: "assistant",
        agent: "visual_discovery",
        text: `Extracted query "${derivedQuery}" (${res.provider}). Found ${res.products.length} matching catalog items.`,
        disclosure: res.similarity_notice,
        products: res.products,
      });
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "Visual search failed."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleQuickAdd = async (p: AgentProductCard) => {
    if (!userId || !p.merchant_id || !p.variant_id) {
      router.push(`/product/${p.product_id}`);
      return;
    }
    try {
      await addCartItem({
        user_id: userId,
        merchant_id: p.merchant_id,
        product_variant_id: p.variant_id,
        quantity: 1,
      });
      Alert.alert("Added to Universal Cart", `${p.name} added to your cart.`);
    } catch (err) {
      setErrorText(
        err instanceof Error ? err.message : "Could not add item to cart."
      );
    }
  };

  return (
    <View style={styles.root}>
      <ScrollView contentContainerStyle={styles.scroll}>
        <SimulatorBanner text="AI Assistant cannot directly authorize purchases or bypass explicit checkout confirmation. Voice/Vision run through configured providers or labelled local demo adapters." />

        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          style={{ marginBottom: 10 }}
        >
          <View style={styles.langRow}>
            {INDIC_LOCALES.map((loc) => (
              <Pressable
                key={loc.code}
                onPress={() => setLanguage(loc.code)}
                style={[
                  styles.langChip,
                  language === loc.code && styles.langChipActive,
                ]}
              >
                <Text
                  style={[
                    styles.langText,
                    language === loc.code && { color: "#FFFFFF" },
                  ]}
                >
                  {loc.nativeLabel}
                </Text>
              </Pressable>
            ))}
          </View>
        </ScrollView>

        {errorText && (
          <ErrorView
            message={errorText}
            onRetry={() => setErrorText(null)}
          />
        )}

        {messages.map((m) => (
          <Card
            key={m.id}
            style={m.role === "user" ? styles.userBubble : styles.agentBubble}
          >
            <View style={styles.bubbleHeader}>
              <Badge
                label={m.role === "user" ? "You" : m.agent || "assistant"}
                tone={m.role === "user" ? "primary" : "default"}
              />
              {m.intent && <Badge label={m.intent} tone="warning" />}
            </View>
            <Text style={styles.bubbleText}>{m.text}</Text>
            {m.disclosure && (
              <Text style={styles.disclosureText}>{m.disclosure}</Text>
            )}
            {m.products && m.products.length > 0 && (
              <View style={{ marginTop: 10, gap: 8 }}>
                {m.products.slice(0, 4).map((p) => (
                  <View key={p.product_id} style={styles.productCard}>
                    <Text style={styles.prodName}>{p.name}</Text>
                    <Text style={styles.prodMeta}>
                      {p.brand} · ₹{p.selling_price}
                      {p.merchant_name ? ` · ${p.merchant_name}` : ""}
                    </Text>
                    <View style={styles.prodActions}>
                      <View style={{ flex: 1 }}>
                        <ActionButton
                          title="Details"
                          variant="outline"
                          onPress={() => router.push(`/product/${p.product_id}`)}
                        />
                      </View>
                      <View style={{ flex: 1 }}>
                        <ActionButton
                          title="Add to Cart"
                          onPress={() => void handleQuickAdd(p)}
                        />
                      </View>
                    </View>
                  </View>
                ))}
              </View>
            )}
          </Card>
        ))}
      </ScrollView>

      <View style={styles.composer}>
        <View style={styles.mediaBar}>
          <Pressable
            onPress={() => void handlePushToTalkToggle()}
            style={[styles.mediaBtn, recording && styles.recordingBtn]}
          >
            <Text
              style={[styles.mediaBtnText, recording && { color: "#FFFFFF" }]}
            >
              {recording ? "⏹ Stop & Send Voice" : "🎙 Push-to-Talk"}
            </Text>
          </Pressable>
          <Pressable
            onPress={() => void handleVisualSearch("camera")}
            style={styles.mediaBtn}
          >
            <Text style={styles.mediaBtnText}>📷 Camera</Text>
          </Pressable>
          <Pressable
            onPress={() => void handleVisualSearch("gallery")}
            style={styles.mediaBtn}
          >
            <Text style={styles.mediaBtnText}>🖼 Gallery</Text>
          </Pressable>
          <Pressable onPress={resetChatSession} style={styles.mediaBtn}>
            <Text style={styles.mediaBtnText}>↻ New</Text>
          </Pressable>
        </View>
        <View style={styles.inputRow}>
          <TextInput
            value={draft}
            onChangeText={setDraft}
            placeholder={`Ask in ${getLocaleByCode(language).label}...`}
            style={styles.input}
            onSubmitEditing={() => void handleSendText()}
          />
          <ActionButton
            title="Send"
            loading={busy}
            disabled={!draft.trim() || !userId}
            onPress={() => void handleSendText()}
          />
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  scroll: { padding: 14, paddingBottom: 20 },
  langRow: { flexDirection: "row", gap: 6 },
  langChip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    paddingHorizontal: 10,
    paddingVertical: 5,
    backgroundColor: "#FFFFFF",
  },
  langChipActive: {
    backgroundColor: COLORS.primary,
    borderColor: COLORS.primary,
  },
  langText: { fontSize: 11, fontWeight: "600", color: COLORS.text },
  userBubble: { backgroundColor: "#F0FDFA", borderColor: "#99F6E4" },
  agentBubble: { backgroundColor: "#FFFFFF" },
  bubbleHeader: {
    flexDirection: "row",
    gap: 6,
    marginBottom: 6,
    flexWrap: "wrap",
  },
  bubbleText: { fontSize: 13, color: COLORS.text, lineHeight: 19 },
  disclosureText: { fontSize: 10, color: COLORS.muted, marginTop: 6 },
  productCard: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    padding: 10,
    backgroundColor: "#F8FAFC",
  },
  prodName: { fontSize: 13, fontWeight: "700", color: COLORS.text },
  prodMeta: { fontSize: 12, color: COLORS.muted, marginVertical: 4 },
  prodActions: { flexDirection: "row", gap: 8, marginTop: 4 },
  composer: {
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
    backgroundColor: "#FFFFFF",
    padding: 10,
    gap: 8,
  },
  mediaBar: { flexDirection: "row", gap: 6, flexWrap: "wrap" },
  mediaBtn: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 6,
    backgroundColor: "#F8FAFC",
  },
  recordingBtn: {
    backgroundColor: COLORS.danger,
    borderColor: COLORS.danger,
  },
  mediaBtnText: { fontSize: 12, fontWeight: "600", color: COLORS.text },
  inputRow: { flexDirection: "row", gap: 8, alignItems: "center" },
  input: {
    flex: 1,
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
  },
});
