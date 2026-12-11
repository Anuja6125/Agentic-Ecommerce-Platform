import React from "react";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
  type ViewStyle,
} from "react-native";

export const COLORS = {
  bg: "#F8FAFC",
  card: "#FFFFFF",
  border: "#E2E8F0",
  text: "#0F172A",
  muted: "#64748B",
  primary: "#0F766E",
  primaryDark: "#115E59",
  primarySoft: "#CCFBF1",
  amberBg: "#FFFBEB",
  amberBorder: "#FCD34D",
  amberText: "#78350F",
  danger: "#B91C1C",
  dangerBg: "#FEF2F2",
  success: "#15803D",
  successBg: "#F0FDF4",
};

export function Card({
  children,
  style,
}: {
  children: React.ReactNode;
  style?: ViewStyle;
}) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function Badge({
  label,
  tone = "default",
}: {
  label: string;
  tone?: "default" | "primary" | "warning" | "success" | "danger";
}) {
  const bg =
    tone === "primary"
      ? COLORS.primarySoft
      : tone === "warning"
        ? COLORS.amberBg
        : tone === "success"
          ? COLORS.successBg
          : tone === "danger"
            ? COLORS.dangerBg
            : "#F1F5F9";
  const fg =
    tone === "primary"
      ? COLORS.primaryDark
      : tone === "warning"
        ? COLORS.amberText
        : tone === "success"
          ? COLORS.success
          : tone === "danger"
            ? COLORS.danger
            : COLORS.text;
  return (
    <View style={[styles.badge, { backgroundColor: bg }]}>
      <Text style={[styles.badgeText, { color: fg }]}>{label}</Text>
    </View>
  );
}

export function ActionButton({
  title,
  onPress,
  variant = "primary",
  disabled = false,
  loading = false,
}: {
  title: string;
  onPress: () => void;
  variant?: "primary" | "outline" | "danger";
  disabled?: boolean;
  loading?: boolean;
}) {
  const isOutline = variant === "outline";
  const isDanger = variant === "danger";
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled || loading}
      style={({ pressed }) => [
        styles.button,
        isOutline && styles.buttonOutline,
        isDanger && styles.buttonDanger,
        (disabled || loading) && styles.buttonDisabled,
        pressed && !disabled && { opacity: 0.85 },
      ]}
    >
      {loading ? (
        <ActivityIndicator
          size="small"
          color={isOutline ? COLORS.primary : "#FFFFFF"}
        />
      ) : (
        <Text
          style={[
            styles.buttonText,
            isOutline && { color: COLORS.primary },
            isDanger && { color: "#FFFFFF" },
          ]}
        >
          {title}
        </Text>
      )}
    </Pressable>
  );
}

export function SimulatorBanner({ text }: { text: string }) {
  return (
    <View style={styles.simBanner}>
      <Text style={styles.simTitle}>Local Sandbox / Simulator Disclosure</Text>
      <Text style={styles.simText}>{text}</Text>
    </View>
  );
}

export function LoadingView({ label = "Loading..." }: { label?: string }) {
  return (
    <View style={styles.centerBox}>
      <ActivityIndicator size="large" color={COLORS.primary} />
      <Text style={styles.mutedText}>{label}</Text>
    </View>
  );
}

export function ErrorView({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <View style={styles.errorBox}>
      <Text style={styles.errorTitle}>Unable to complete request</Text>
      <Text style={styles.errorText}>{message}</Text>
      {onRetry && (
        <View style={{ marginTop: 10 }}>
          <ActionButton title="Retry" variant="outline" onPress={onRetry} />
        </View>
      )}
    </View>
  );
}

export function EmptyView({
  title,
  subtitle,
}: {
  title: string;
  subtitle: string;
}) {
  return (
    <View style={styles.centerBox}>
      <Text style={styles.emptyTitle}>{title}</Text>
      <Text style={styles.mutedText}>{subtitle}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: COLORS.card,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: COLORS.border,
    padding: 14,
    marginBottom: 12,
  },
  badge: {
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 6,
    alignSelf: "flex-start",
  },
  badgeText: {
    fontSize: 11,
    fontWeight: "600",
  },
  button: {
    backgroundColor: COLORS.primary,
    paddingVertical: 11,
    paddingHorizontal: 14,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
  },
  buttonOutline: {
    backgroundColor: "#FFFFFF",
    borderWidth: 1,
    borderColor: COLORS.primary,
  },
  buttonDanger: {
    backgroundColor: COLORS.danger,
  },
  buttonDisabled: {
    opacity: 0.45,
  },
  buttonText: {
    color: "#FFFFFF",
    fontSize: 14,
    fontWeight: "600",
  },
  simBanner: {
    backgroundColor: COLORS.amberBg,
    borderColor: COLORS.amberBorder,
    borderWidth: 1,
    borderRadius: 10,
    padding: 10,
    marginBottom: 12,
  },
  simTitle: {
    color: COLORS.amberText,
    fontSize: 12,
    fontWeight: "700",
    marginBottom: 2,
  },
  simText: {
    color: COLORS.amberText,
    fontSize: 11,
    lineHeight: 16,
  },
  centerBox: {
    alignItems: "center",
    justifyContent: "center",
    paddingVertical: 32,
    paddingHorizontal: 16,
    gap: 8,
  },
  mutedText: {
    color: COLORS.muted,
    fontSize: 13,
    textAlign: "center",
  },
  emptyTitle: {
    color: COLORS.text,
    fontSize: 15,
    fontWeight: "700",
  },
  errorBox: {
    backgroundColor: COLORS.dangerBg,
    borderColor: "#FCA5A5",
    borderWidth: 1,
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
  },
  errorTitle: {
    color: COLORS.danger,
    fontSize: 14,
    fontWeight: "700",
    marginBottom: 4,
  },
  errorText: {
    color: COLORS.danger,
    fontSize: 12,
  },
});
