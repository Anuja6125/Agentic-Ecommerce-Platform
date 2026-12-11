import {
  apiFetch,
  getRuntimeAuthSession,
  setRuntimeAuthSession,
} from "@/lib/api-client";
import type { DemoUserSummary } from "@/types/api";

export interface DemoLoginResponse {
  access_token: string;
  token_type: "Bearer";
  expires_in: number;
  auth_mode: string;
  is_demo_auth: boolean;
  disclaimer: string;
  user: DemoUserSummary;
}

const _inFlightLogins = new Map<string, Promise<DemoLoginResponse | null>>();

export async function ensureDemoLogin(
  userId: string
): Promise<DemoLoginResponse | null> {
  if (!userId) return null;
  const current = getRuntimeAuthSession();
  if (current.token && current.userId === userId) {
    return null;
  }

  const pending = _inFlightLogins.get(userId);
  if (pending) return pending;

  const task = apiFetch<DemoLoginResponse>("/api/v1/auth/demo-login", {
    method: "POST",
    body: JSON.stringify({ user_id: userId, channel: "web" }),
  })
    .then((res) => {
      setRuntimeAuthSession(res.access_token, res.user.id);
      if (typeof window !== "undefined") {
        window.dispatchEvent(
          new CustomEvent("agentic-auth-changed", {
            detail: { userId: res.user.id, fullName: res.user.full_name },
          })
        );
      }
      return res;
    })
    .catch(() => null)
    .finally(() => {
      _inFlightLogins.delete(userId);
    });

  _inFlightLogins.set(userId, task);
  return task;
}

export async function logoutDemoSession(): Promise<void> {
  try {
    const { token } = getRuntimeAuthSession();
    if (token) {
      await apiFetch("/api/v1/auth/logout", { method: "POST" });
    }
  } finally {
    setRuntimeAuthSession(null, null);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("agentic-auth-changed", { detail: null }));
    }
  }
}
