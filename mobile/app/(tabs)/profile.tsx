import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import React, { useEffect, useState } from "react";
import {
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Switch,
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
  LoadingView,
} from "@/components/ui";
import { useSession } from "@/context/session-context";
import {
  deleteUserAccount,
  fetchUserDetail,
  logoutDemoSession,
  setVoiceConsent,
  setWatchdogWhatsappConsent,
  updateUserPreferences,
} from "@/lib/commerce-api";
import { INDIC_LOCALES } from "@/lib/indic-locales";

export default function PreferencesAndConsentScreen() {
  const router = useRouter();
  const {
    userId,
    authToken,
    language,
    setLanguage,
    apiBaseUrl,
    setApiUrl,
    signOutSession,
  } = useSession();

  const [shoeSize, setShoeSize] = useState("");
  const [clothingSize, setClothingSize] = useState("");
  const [brandsText, setBrandsText] = useState("");
  const [budgetMax, setBudgetMax] = useState("");
  const [voiceConsent, setVoiceConsentState] = useState(false);
  const [whatsappConsent, setWhatsappConsentState] = useState(false);
  const [urlDraft, setUrlDraft] = useState(apiBaseUrl);
  const [saving, setSaving] = useState(false);

  const userQuery = useQuery({
    queryKey: ["user-detail", userId],
    queryFn: () => fetchUserDetail(userId!),
    enabled: Boolean(userId),
  });

  useEffect(() => {
    const data = userQuery.data;
    if (!data) return;
    setShoeSize(data.preferences?.shoe_size ?? "");
    setClothingSize(data.preferences?.clothing_sizes?.top ?? "");
    setBrandsText((data.preferences?.preferred_brands ?? []).join(", "));
    setBudgetMax(data.preferences?.budget_max_inr ?? "");
    const vc = data.consents.find((c) => c.consent_type === "VOICE_PROCESSING");
    const wc = data.consents.find(
      (c) => c.consent_type === "MARKETING_WHATSAPP"
    );
    setVoiceConsentState(Boolean(vc?.granted));
    setWhatsappConsentState(Boolean(wc?.granted));
  }, [userQuery.data]);

  const handleSavePrefs = async () => {
    if (!userId) return;
    const rawBudget = budgetMax.trim();
    if (rawBudget && (Number.isNaN(Number(rawBudget)) || Number(rawBudget) <= 0)) {
      Alert.alert(
        "Validation Error",
        "Max Budget (INR) must be a positive number."
      );
      return;
    }
    setSaving(true);
    try {
      await updateUserPreferences(userId, {
        preferred_language: language,
        shoe_size: shoeSize.trim() || null,
        clothing_sizes: clothingSize.trim()
          ? { top: clothingSize.trim() }
          : undefined,
        preferred_brands: brandsText
          .split(",")
          .map((b) => b.trim())
          .filter(Boolean),
        budget_max_inr: rawBudget || null,
      });
      await userQuery.refetch();
      Alert.alert("Preferences Saved", "Updated in PostgreSQL shopper memory.");
    } catch (err) {
      Alert.alert(
        "Save Failed",
        err instanceof Error ? err.message : "Could not save preferences."
      );
    } finally {
      setSaving(false);
    }
  };

  const handleToggleVoiceConsent = async (granted: boolean) => {
    if (!userId) return;
    setVoiceConsentState(granted);
    try {
      await setVoiceConsent({ user_id: userId, granted });
      await userQuery.refetch();
    } catch (err) {
      setVoiceConsentState(!granted);
      Alert.alert(
        "Consent Update Failed",
        err instanceof Error ? err.message : "Failed."
      );
    }
  };

  const handleToggleWhatsappConsent = async (granted: boolean) => {
    if (!userId) return;
    setWhatsappConsentState(granted);
    try {
      await setWatchdogWhatsappConsent({ user_id: userId, granted });
      await userQuery.refetch();
    } catch (err) {
      setWhatsappConsentState(!granted);
      Alert.alert(
        "Consent Update Failed",
        err instanceof Error ? err.message : "Failed."
      );
    }
  };

  if (userQuery.isLoading) {
    return <LoadingView label="Loading shopper profile..." />;
  }
  if (userQuery.isError) {
    return (
      <View style={styles.container}>
        <ErrorView
          message={userQuery.error.message}
          onRetry={() => void userQuery.refetch()}
        />
      </View>
    );
  }

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <Card>
        <Text style={styles.title}>{userQuery.data?.full_name}</Text>
        <Text style={styles.sub}>{userQuery.data?.email}</Text>
        <View style={{ marginTop: 6 }}>
          <Badge
            label={
              authToken
                ? "Demo JWT Session Active (Non-Production)"
                : "Guest Mode (Select Shopper to Sign In)"
            }
            tone={authToken ? "success" : "warning"}
          />
        </View>
        <View style={{ marginTop: 8, gap: 8 }}>
          <ActionButton
            title="Switch Shopper / Onboarding"
            variant="outline"
            onPress={() => router.replace("/")}
          />
          <ActionButton
            title="Privacy Policy & Data Safety"
            variant="outline"
            onPress={() => router.push("/privacy")}
          />
          {authToken && (
            <ActionButton
              title="Sign Out Demo Session"
              variant="outline"
              onPress={async () => {
                try {
                  await logoutDemoSession();
                } catch {
                  // ignore revocation network errors on signout
                }
                signOutSession();
                router.replace("/");
              }}
            />
          )}
          {userId && (
            <ActionButton
              title="Delete Account"
              variant="danger"
              onPress={() => {
                Alert.alert(
                  "Delete Shopper Account",
                  "This will deactivate your shopper profile and sign you out. Continue?",
                  [
                    { text: "Cancel", style: "cancel" },
                    {
                      text: "Delete Account",
                      style: "destructive",
                      onPress: async () => {
                        try {
                          await deleteUserAccount(userId);
                          try {
                            await logoutDemoSession();
                          } catch {}
                          signOutSession();
                          router.replace("/");
                        } catch (err) {
                          Alert.alert(
                            "Delete Failed",
                            err instanceof Error ? err.message : "Could not delete account."
                          );
                        }
                      },
                    },
                  ]
                );
              }}
            />
          )}
        </View>
      </Card>

      <Card>
        <Text style={styles.sectionTitle}>Shopping Memory & Sizes</Text>
        <Text style={styles.label}>Shoe Size</Text>
        <TextInput
          value={shoeSize}
          onChangeText={setShoeSize}
          placeholder="e.g. UK 9"
          style={styles.input}
        />
        <Text style={styles.label}>Clothing Size</Text>
        <TextInput
          value={clothingSize}
          onChangeText={setClothingSize}
          placeholder="e.g. L"
          style={styles.input}
        />
        <Text style={styles.label}>Preferred Brands (comma-separated)</Text>
        <TextInput
          value={brandsText}
          onChangeText={setBrandsText}
          placeholder="Nike, Adidas, Sony"
          style={styles.input}
        />
        <Text style={styles.label}>Max Budget (INR)</Text>
        <TextInput
          value={budgetMax}
          onChangeText={setBudgetMax}
          keyboardType="numeric"
          placeholder="2500.00"
          style={styles.input}
        />

        <Text style={styles.label}>Preferred Indic Language</Text>
        <View style={styles.chips}>
          {INDIC_LOCALES.map((loc) => (
            <Pressable
              key={loc.code}
              onPress={() => setLanguage(loc.code)}
              style={[
                styles.chip,
                language === loc.code && styles.chipActive,
              ]}
            >
              <Text
                style={[
                  styles.chipText,
                  language === loc.code && { color: "#FFFFFF" },
                ]}
              >
                {loc.nativeLabel}
              </Text>
            </Pressable>
          ))}
        </View>

        <View style={{ marginTop: 12 }}>
          <ActionButton
            title="Save Preferences"
            loading={saving}
            onPress={() => void handleSavePrefs()}
          />
        </View>
      </Card>

      <Card>
        <Text style={styles.sectionTitle}>DPDP Purpose-Specific Consents</Text>
        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.toggleTitle}>Voice Processing Consent</Text>
            <Text style={styles.sub}>
              Required before push-to-talk speech transcription. No background
              recording is ever performed.
            </Text>
          </View>
          <Switch
            value={voiceConsent}
            onValueChange={(v) => void handleToggleVoiceConsent(v)}
            trackColor={{ true: COLORS.primary, false: "#CBD5E1" }}
          />
        </View>
        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.toggleTitle}>WhatsApp Price Alert Consent</Text>
            <Text style={styles.sub}>
              Controls simulated WhatsApp alert dispatch for price drops &
              restocks.
            </Text>
          </View>
          <Switch
            value={whatsappConsent}
            onValueChange={(v) => void handleToggleWhatsappConsent(v)}
            trackColor={{ true: COLORS.primary, false: "#CBD5E1" }}
          />
        </View>
        <Badge
          label="UPI AutoPay & Auto-Order: Disabled by Policy"
          tone="warning"
        />
      </Card>

      <Card>
        <Text style={styles.sectionTitle}>Backend Endpoint</Text>
        <TextInput
          value={urlDraft}
          onChangeText={setUrlDraft}
          autoCapitalize="none"
          style={styles.input}
        />
        <ActionButton
          title="Update Backend URL"
          variant="outline"
          onPress={() => {
            setApiUrl(urlDraft);
            Alert.alert("Updated", `API base URL set to ${urlDraft}`);
          }}
        />
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 14, paddingBottom: 32 },
  title: { fontSize: 18, fontWeight: "800", color: COLORS.text },
  sub: { fontSize: 12, color: COLORS.muted, marginTop: 2 },
  sectionTitle: { fontSize: 15, fontWeight: "700", color: COLORS.text, marginBottom: 8 },
  label: { fontSize: 12, fontWeight: "600", color: COLORS.text, marginBottom: 4 },
  input: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
    marginBottom: 10,
  },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 4 },
  chip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 16,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  chipActive: { backgroundColor: COLORS.primary, borderColor: COLORS.primary },
  chipText: { fontSize: 11, fontWeight: "600", color: COLORS.text },
  toggleRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingVertical: 8,
    borderTopWidth: 1,
    borderTopColor: COLORS.border,
  },
  toggleTitle: { fontSize: 13, fontWeight: "700", color: COLORS.text },
});
