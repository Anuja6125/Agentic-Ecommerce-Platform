/**
 * Environment-based public configuration for the Expo Mobile App.
 * SECURITY: Never place API secrets, webhook secrets, or private keys here.
 */

const DEFAULT_API_URL =
  process.env.EXPO_PUBLIC_API_URL?.trim() || "http://10.0.2.2:8000";

export const APP_ENV = (process.env.EXPO_PUBLIC_APP_ENV?.trim() || "development") as
  | "development"
  | "staging"
  | "production";

export const AUTH_MODE = (process.env.EXPO_PUBLIC_AUTH_MODE?.trim() || "demo_jwt") as
  | "demo_jwt"
  | "oidc";

export const IS_PRODUCTION_RELEASE =
  APP_ENV === "production" || AUTH_MODE === "oidc";

let runtimeApiUrlOverride: string | null = null;

export const APP_DISPLAY_NAME =
  process.env.EXPO_PUBLIC_APP_NAME?.trim() || "Wildcatter Commerce";

export const DEEP_LINK_SCHEME = "agenticcommerce";

export function isHttpsUrl(url: string): boolean {
  return /^https:\/\/[a-z0-9.-]+/i.test(url.trim());
}

export function getApiBaseUrl(): string {
  const active = (runtimeApiUrlOverride || DEFAULT_API_URL).replace(/\/+$/, "");
  if (IS_PRODUCTION_RELEASE && !isHttpsUrl(active)) {
    throw new Error(
      "Production builds require an HTTPS backend URL (EXPO_PUBLIC_API_URL=https://...)."
    );
  }
  return active;
}

export function setRuntimeApiBaseUrl(url: string | null): void {
  const cleaned = url?.trim() || "";
  if (!cleaned) {
    runtimeApiUrlOverride = null;
    return;
  }
  if (IS_PRODUCTION_RELEASE && !isHttpsUrl(cleaned)) {
    throw new Error("Cleartext HTTP endpoints are blocked in production builds.");
  }
  runtimeApiUrlOverride = cleaned.replace(/\/+$/, "");
}

export function buildPaymentReturnUrl(paymentReference: string): string {
  return `${DEEP_LINK_SCHEME}://payment-return?ref=${encodeURIComponent(paymentReference)}`;
}
