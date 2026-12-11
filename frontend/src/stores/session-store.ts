import { create } from "zustand";

import type { IndicLocale } from "@/types/api";

interface SessionState {
  locale: IndicLocale;
  channel: "web";
  sessionId: string | null;
  pendingAiPrompt: string | null;
  setLocale: (locale: IndicLocale) => void;
  setSessionId: (sessionId: string | null) => void;
  setPendingAiPrompt: (prompt: string | null) => void;
}

export const useSessionStore = create<SessionState>((set) => ({
  locale: "en-IN",
  channel: "web",
  sessionId: null,
  pendingAiPrompt: null,
  setLocale: (locale) => set({ locale }),
  setSessionId: (sessionId) => set({ sessionId }),
  setPendingAiPrompt: (pendingAiPrompt) => set({ pendingAiPrompt }),
}));
