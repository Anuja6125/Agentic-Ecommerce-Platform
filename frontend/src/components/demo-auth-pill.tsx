"use client";

import { KeyRound, LogOut } from "lucide-react";
import { useEffect, useState } from "react";

import { getRuntimeAuthSession } from "@/lib/api-client";
import { logoutDemoSession } from "@/lib/auth";

export function DemoAuthPill() {
  const [signedInUserId, setSignedInUserId] = useState<string | null>(null);

  useEffect(() => {
    const sync = () => {
      const s = getRuntimeAuthSession();
      setSignedInUserId(s.token ? s.userId : null);
    };
    sync();
    window.addEventListener("agentic-auth-changed", sync);
    return () => {
      window.removeEventListener("agentic-auth-changed", sync);
    };
  }, []);

  if (!signedInUserId) {
    return (
      <span
        title="Demo session inactive (production requires OIDC/Cognito login)"
        className="inline-flex items-center gap-1 rounded-md border border-dashed px-2 py-1 text-[11px] text-muted-foreground"
      >
        <KeyRound className="h-3 w-3" />
        Demo Auth: Guest
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-50 px-2 py-1 text-[11px] font-medium text-emerald-900">
      <KeyRound className="h-3 w-3 text-emerald-700" />
      <span>Demo JWT</span>
      <button
        type="button"
        title="Sign out and revoke demo session token"
        onClick={() => void logoutDemoSession()}
        className="inline-flex items-center text-emerald-700 hover:text-destructive"
      >
        <LogOut className="h-3 w-3" />
      </button>
    </span>
  );
}
