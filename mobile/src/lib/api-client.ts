import { getApiBaseUrl } from "@/config/env";

let _runtimeAuthToken: string | null = null;

export function setRuntimeAuthToken(token: string | null): void {
  _runtimeAuthToken = token;
}

export function getRuntimeAuthToken(): string | null {
  return _runtimeAuthToken;
}

export class MobileApiError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly payload: unknown;
  readonly isNetworkError: boolean;
  readonly isExpiredSession: boolean;

  constructor(params: {
    message: string;
    status: number;
    errorCode?: string;
    payload?: unknown;
    isNetworkError?: boolean;
  }) {
    super(params.message);
    this.name = "MobileApiError";
    this.status = params.status;
    this.errorCode = params.errorCode ?? "API_ERROR";
    this.payload = params.payload;
    this.isNetworkError = Boolean(params.isNetworkError);
    this.isExpiredSession =
      params.status === 401 ||
      params.errorCode === "CHECKOUT_EXPIRED" ||
      params.errorCode === "SESSION_EXPIRED";
  }
}

export interface ApiFetchOptions extends RequestInit {
  timeoutMs?: number;
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {}
): Promise<T> {
  const { timeoutMs = 15000, headers, ...rest } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = path.startsWith("http") ? path : `${getApiBaseUrl()}${path}`;

  try {
    const reqHeaders = (headers ?? {}) as Record<string, string>;
    const authHeader: Record<string, string> =
      _runtimeAuthToken && !("Authorization" in reqHeaders)
        ? { Authorization: `Bearer ${_runtimeAuthToken}` }
        : {};
    const response = await fetch(url, {
      ...rest,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        ...authHeader,
        ...reqHeaders,
      },
    });

    const contentType = response.headers.get("content-type") ?? "";
    const isJson = contentType.includes("application/json");
    const body = isJson ? await response.json() : await response.text();

    if (!response.ok) {
      const errorCode =
        typeof body === "object" && body !== null && "error_code" in body
          ? String((body as { error_code: unknown }).error_code)
          : `HTTP_${response.status}`;
      const message =
        typeof body === "object" && body !== null && "message" in body
          ? String((body as { message: unknown }).message)
          : typeof body === "object" && body !== null && "detail" in body
            ? String((body as { detail: unknown }).detail)
            : `Request failed with status ${response.status}`;

      throw new MobileApiError({
        message,
        status: response.status,
        errorCode,
        payload: body,
      });
    }

    return body as T;
  } catch (err) {
    if (err instanceof MobileApiError) {
      throw err;
    }
    const isAbort = err instanceof Error && err.name === "AbortError";
    throw new MobileApiError({
      message: isAbort
        ? "Request timed out. Check your backend connection and retry."
        : "Network unavailable. Unable to reach the Agentic Commerce backend.",
      status: 0,
      errorCode: isAbort ? "REQUEST_TIMEOUT" : "NETWORK_UNAVAILABLE",
      isNetworkError: true,
    });
  } finally {
    clearTimeout(timer);
  }
}
