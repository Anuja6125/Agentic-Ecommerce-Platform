import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import React, { useEffect, useState } from "react";
import {
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import {
  ActionButton,
  Badge,
  COLORS,
  Card,
  ErrorView,
  LoadingView,
  SimulatorBanner,
} from "@/components/ui";
import { APP_DISPLAY_NAME, IS_PRODUCTION_RELEASE } from "@/config/env";
import { useSession } from "@/context/session-context";
import { checkBackendHealth, demoLogin, fetchUsers } from "@/lib/commerce-api";
import { INDIC_LOCALES } from "@/lib/indic-locales";

export default function WelcomeOnboardingScreen() {
  const router = useRouter();
  const {
    userId,
    authToken,
    language,
    apiBaseUrl,
    setActiveUser,
    setLanguage,
    setApiUrl,
    completeOnboarding,
  } = useSession();

  const [urlInput, setUrlInput] = useState(apiBaseUrl);
  const [signingIn, setSigningIn] = useState(false);

  const healthQuery = useQuery({
    queryKey: ["backend-health", apiBaseUrl],
    queryFn: checkBackendHealth,
  });

  const usersQuery = useQuery({
    queryKey: ["users", apiBaseUrl],
    queryFn: fetchUsers,
  });

  useEffect(() => {
    const first = usersQuery.data?.[0];
    if (!userId && first) {
      void demoLogin(first.id)
        .then((res) => setActiveUser(first.id, first.full_name, res.access_token))
        .catch(() => setActiveUser(first.id, first.full_name, null));
    }
  }, [userId, usersQuery.data, setActiveUser]);

  const handleContinue = async () => {
    if (!userId) return;
    if (!authToken) {
      setSigningIn(true);
      try {
        const res = await demoLogin(userId);
        setActiveUser(res.user.id, res.user.full_name, res.access_token);
      } catch {
        // fallback if offline
      } finally {
        setSigningIn(false);
      }
    }
    completeOnboarding();
    router.replace("/(tabs)/chat");
  };

  return (
    <SafeAreaView style={styles.safe}>
      <ScrollView contentContainerStyle={styles.container}>
        <Badge label="Expo React Native • India" tone="primary" />
        <Text style={styles.title}>{APP_DISPLAY_NAME}</Text>
        <Text style={styles.subtitle}>
          Autonomous multi-merchant shopping assistant with Indic voice, visual
          search, deterministic checkout, and sandbox UPI rails.
        </Text>

        <SimulatorBanner text="Connected directly to the existing FastAPI backend. Payments, tracking, ONDC sellers, and voice/vision fallbacks operate in local simulator mode when external provider keys are unset." />

        <Card>
          <Text style={styles.cardTitle}>1. Backend API Endpoint</Text>
          <Text style={styles.hint}>
            Android Emulator: http://10.0.2.2:8000 · Physical device on Wi-Fi:
            http://&lt;LAN-IP&gt;:8000
          </Text>
          <TextInput
            value={urlInput}
            onChangeText={setUrlInput}
            autoCapitalize="none"
            autoCorrect={false}
            style={styles.input}
            placeholder="http://10.0.2.2:8000"
          />
          <View style={styles.row}>
            <View style={{ flex: 1 }}>
              <ActionButton
                title="Apply & Test Connection"
                variant="outline"
                onPress={() => {
                  setApiUrl(urlInput);
                  void healthQuery.refetch();
                  void usersQuery.refetch();
                }}
              />
            </View>
          </View>
          <View style={{ marginTop: 8 }}>
            {healthQuery.isLoading ? (
              <Badge label="Checking backend..." />
            ) : healthQuery.isError ? (
              <Badge
                label={`Unreachable: ${healthQuery.error.message}`}
                tone="danger"
              />
            ) : (
              <Badge
                label={`Connected (${healthQuery.data?.status} · ${healthQuery.data?.aws_region})`}
                tone="success"
              />
            )}
          </View>
        </Card>

        <Card>
          <Text style={styles.cardTitle}>2. Choose Shopper Profile</Text>
          {IS_PRODUCTION_RELEASE ? (
            <ErrorView
              message="Demo authentication is disabled in production builds. Configure OIDC/Cognito authentication before shipping."
            />
          ) : usersQuery.isLoading ? (
            <LoadingView label="Loading seeded shoppers..." />
          ) : usersQuery.isError ? (
            <ErrorView
              message={usersQuery.error.message}
              onRetry={() => void usersQuery.refetch()}
            />
          ) : (
            usersQuery.data?.map((u) => {
              const selected = u.id === userId;
              return (
                <Pressable
                  key={u.id}
                  onPress={async () => {
                    try {
                      const res = await demoLogin(u.id);
                      setActiveUser(u.id, u.full_name, res.access_token);
                    } catch {
                      setActiveUser(u.id, u.full_name, null);
                    }
                  }}
                  style={[styles.pickRow, selected && styles.pickRowActive]}
                >
                  <Text style={styles.pickName}>{u.full_name}</Text>
                  <Text style={styles.pickSub}>{u.email}</Text>
                </Pressable>
              );
            })
          )}
        </Card>

        <Card>
          <Text style={styles.cardTitle}>
            3. Preferred Indic Language (9 Supported)
          </Text>
          <View style={styles.chipGrid}>
            {INDIC_LOCALES.map((loc) => {
              const active = loc.code === language;
              return (
                <Pressable
                  key={loc.code}
                  onPress={() => setLanguage(loc.code)}
                  style={[styles.chip, active && styles.chipActive]}
                >
                  <Text
                    style={[styles.chipText, active && styles.chipTextActive]}
                  >
                    {loc.nativeLabel}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        </Card>

        <ActionButton
          title="Start Shopping"
          disabled={!userId || IS_PRODUCTION_RELEASE}
          loading={signingIn}
          onPress={() => void handleContinue()}
        />
        <View style={{ marginTop: 10 }}>
          <ActionButton
            title="Privacy Policy & Data Safety"
            variant="outline"
            onPress={() => router.push("/privacy")}
          />
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 18, paddingBottom: 40 },
  title: {
    fontSize: 26,
    fontWeight: "800",
    color: COLORS.text,
    marginTop: 8,
  },
  subtitle: {
    fontSize: 13,
    color: COLORS.muted,
    marginTop: 4,
    marginBottom: 14,
    lineHeight: 19,
  },
  cardTitle: {
    fontSize: 15,
    fontWeight: "700",
    color: COLORS.text,
    marginBottom: 8,
  },
  hint: { fontSize: 11, color: COLORS.muted, marginBottom: 8 },
  input: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    paddingHorizontal: 10,
    paddingVertical: 9,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
    marginBottom: 10,
  },
  row: { flexDirection: "row", gap: 8 },
  pickRow: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 8,
    padding: 10,
    marginBottom: 8,
  },
  pickRowActive: {
    borderColor: COLORS.primary,
    backgroundColor: COLORS.primarySoft,
  },
  pickName: { fontSize: 14, fontWeight: "700", color: COLORS.text },
  pickSub: { fontSize: 12, color: COLORS.muted },
  chipGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: {
    borderWidth: 1,
    borderColor: COLORS.border,
    borderRadius: 20,
    paddingHorizontal: 12,
    paddingVertical: 6,
    backgroundColor: "#FFFFFF",
  },
  chipActive: {
    borderColor: COLORS.primary,
    backgroundColor: COLORS.primary,
  },
  chipText: { fontSize: 12, color: COLORS.text, fontWeight: "600" },
  chipTextActive: { color: "#FFFFFF" },
});
