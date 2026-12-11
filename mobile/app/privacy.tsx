import React from "react";
import { ScrollView, StyleSheet, Text } from "react-native";

import { Badge, COLORS, Card } from "@/components/ui";

export default function PrivacyPolicyScreen() {
  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      <Badge label="Privacy & Data Safety (Draft)" tone="primary" />
      <Text style={styles.title}>Wildcatter Commerce Privacy Policy</Text>

      <Card>
        <Text style={styles.heading}>1. Data We Collect</Text>
        <Text style={styles.body}>
          • Account & Profile: Name, email, phone number, delivery addresses,
          and shopping preferences (clothing/shoe sizes, preferred brands,
          preferred Indic language).{"\n"}• Commerce & Orders: Cart items,
          checkout snapshots, order history, return/refund requests.{"\n"}•
          Voice & Images (Optional, Consent-Gated): Push-to-talk audio and
          product photos used strictly for shopping discovery. No background
          microphone recording is performed.
        </Text>
      </Card>

      <Card>
        <Text style={styles.heading}>2. Sensitive Payment Data</Text>
        <Text style={styles.body}>
          Wildcatter Commerce NEVER collects, stores, or transmits UPI PINs,
          raw card numbers, or CVV credentials. All payment flows in this MVP
          use local sandbox adapters (`local_sandbox`) and are clearly disclosed.
        </Text>
      </Card>

      <Card>
        <Text style={styles.heading}>3. Security & Account Deletion</Text>
        <Text style={styles.body}>
          Production builds enforce HTTPS-only communication and disable
          automatic ordering (`auto_order_payment_auth_enabled=false`). You may
          delete your account and revoke your active session at any time from
          the Profile tab (&ldquo;Delete Account&rdquo;).
        </Text>
      </Card>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: COLORS.bg },
  container: { padding: 16, paddingBottom: 32 },
  title: {
    fontSize: 20,
    fontWeight: "800",
    color: COLORS.text,
    marginVertical: 10,
  },
  heading: {
    fontSize: 15,
    fontWeight: "700",
    color: COLORS.text,
    marginBottom: 6,
  },
  body: { fontSize: 13, color: COLORS.muted, lineHeight: 20 },
});
