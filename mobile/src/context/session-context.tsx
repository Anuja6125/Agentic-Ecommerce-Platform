import AsyncStorage from "@react-native-async-storage/async-storage";
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { getApiBaseUrl, setRuntimeApiBaseUrl } from "@/config/env";
import { setRuntimeAuthToken } from "@/lib/api-client";
import type { IndicLanguageCode } from "@/lib/indic-locales";

const STORAGE_KEY = "agentic_commerce_mobile_session_v1";

function generateUuidV4(): string {
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = Math.floor(Math.random() * 16);
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

interface PersistedSessionState {
  userId: string | null;
  userName: string | null;
  authToken: string | null;
  chatSessionId: string;
  language: IndicLanguageCode;
  apiBaseUrl: string;
  onboarded: boolean;
  comparisonIds: string[];
}

interface SessionContextValue extends PersistedSessionState {
  hydrated: boolean;
  setActiveUser: (userId: string, userName: string, authToken?: string | null) => void;
  setAuthToken: (authToken: string | null) => void;
  signOutSession: () => void;
  setLanguage: (lang: IndicLanguageCode) => void;
  setApiUrl: (url: string) => void;
  completeOnboarding: () => void;
  resetChatSession: () => void;
  toggleCompareProduct: (productId: string) => void;
  clearComparison: () => void;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [hydrated, setHydrated] = useState(false);
  const [state, setState] = useState<PersistedSessionState>({
    userId: null,
    userName: null,
    authToken: null,
    chatSessionId: generateUuidV4(),
    language: "en",
    apiBaseUrl: getApiBaseUrl(),
    onboarded: false,
    comparisonIds: [],
  });

  useEffect(() => {
    let mounted = true;
    AsyncStorage.getItem(STORAGE_KEY)
      .then((raw) => {
        if (!mounted || !raw) return;
        const parsed = JSON.parse(raw) as Partial<PersistedSessionState>;
        if (parsed.apiBaseUrl) {
          setRuntimeApiBaseUrl(parsed.apiBaseUrl);
        }
        if (parsed.authToken) {
          setRuntimeAuthToken(parsed.authToken);
        }
        setState((prev) => ({
          ...prev,
          ...parsed,
          chatSessionId: parsed.chatSessionId || prev.chatSessionId,
          comparisonIds: Array.isArray(parsed.comparisonIds)
            ? parsed.comparisonIds.slice(0, 3)
            : [],
        }));
      })
      .catch(() => {})
      .finally(() => {
        if (mounted) setHydrated(true);
      });
    return () => {
      mounted = false;
    };
  }, []);

  const persist = useCallback((next: PersistedSessionState) => {
    AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(next)).catch(() => {});
  }, []);

  const update = useCallback(
    (updater: (prev: PersistedSessionState) => PersistedSessionState) => {
      setState((prev) => {
        const next = updater(prev);
        persist(next);
        return next;
      });
    },
    [persist]
  );

  const value = useMemo<SessionContextValue>(
    () => ({
      ...state,
      hydrated,
      setActiveUser: (userId, userName, authToken = null) => {
        if (authToken !== undefined) {
          setRuntimeAuthToken(authToken);
        }
        update((prev) => ({
          ...prev,
          userId,
          userName,
          authToken: authToken !== undefined ? authToken : prev.authToken,
        }));
      },
      setAuthToken: (authToken) => {
        setRuntimeAuthToken(authToken);
        update((prev) => ({ ...prev, authToken }));
      },
      signOutSession: () => {
        setRuntimeAuthToken(null);
        update((prev) => ({
          ...prev,
          userId: null,
          userName: null,
          authToken: null,
          onboarded: false,
        }));
      },
      setLanguage: (language) => update((prev) => ({ ...prev, language })),
      setApiUrl: (url) => {
        setRuntimeApiBaseUrl(url);
        update((prev) => ({ ...prev, apiBaseUrl: getApiBaseUrl() }));
      },
      completeOnboarding: () =>
        update((prev) => ({ ...prev, onboarded: true })),
      resetChatSession: () =>
        update((prev) => ({ ...prev, chatSessionId: generateUuidV4() })),
      toggleCompareProduct: (productId) =>
        update((prev) => {
          const exists = prev.comparisonIds.includes(productId);
          const comparisonIds = exists
            ? prev.comparisonIds.filter((id) => id !== productId)
            : [...prev.comparisonIds, productId].slice(-3);
          return { ...prev, comparisonIds };
        }),
      clearComparison: () =>
        update((prev) => ({ ...prev, comparisonIds: [] })),
    }),
    [state, hydrated, update]
  );

  return (
    <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
  );
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) {
    throw new Error("useSession must be used inside SessionProvider.");
  }
  return ctx;
}
