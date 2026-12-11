import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Linking from "expo-linking";
import { Stack, useRouter } from "expo-router";
import { StatusBar } from "expo-status-bar";
import React, { useEffect, useState } from "react";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { SessionProvider } from "@/context/session-context";

function DeepLinkBridge() {
  const router = useRouter();

  useEffect(() => {
    const handleUrl = (url: string | null) => {
      if (!url) return;
      const parsed = Linking.parse(url);
      const refParam = parsed.queryParams?.ref;
      if (
        parsed.hostname === "payment-return" &&
        typeof refParam === "string" &&
        refParam.length > 0
      ) {
        // Never trust redirect status; always navigate to server-verified payment screen
        router.push(`/payment/${encodeURIComponent(refParam)}`);
      }
    };

    Linking.getInitialURL().then(handleUrl).catch(() => {});
    const sub = Linking.addEventListener("url", (event) => handleUrl(event.url));
    return () => sub.remove();
  }, [router]);

  return null;
}

export default function RootLayout() {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            staleTime: 15_000,
          },
        },
      })
  );

  return (
    <SafeAreaProvider>
      <QueryClientProvider client={queryClient}>
        <SessionProvider>
          <StatusBar style="dark" />
          <DeepLinkBridge />
          <Stack
            screenOptions={{
              headerStyle: { backgroundColor: "#FFFFFF" },
              headerTintColor: "#0F172A",
              headerTitleStyle: { fontWeight: "700", fontSize: 16 },
            }}
          >
            <Stack.Screen name="index" options={{ headerShown: false }} />
            <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
            <Stack.Screen
              name="product/[id]"
              options={{ title: "Product & Comparison" }}
            />
            <Stack.Screen
              name="checkout"
              options={{ title: "Checkout & Confirmation" }}
            />
            <Stack.Screen
              name="payment/[ref]"
              options={{ title: "UPI Payment Status" }}
            />
            <Stack.Screen
              name="privacy"
              options={{ title: "Privacy Policy & Data Safety" }}
            />
          </Stack>
        </SessionProvider>
      </QueryClientProvider>
    </SafeAreaProvider>
  );
}
