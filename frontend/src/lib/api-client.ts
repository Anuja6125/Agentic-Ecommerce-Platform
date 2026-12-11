export class ApiError extends Error {
  public readonly status: number;
  public readonly payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

export function getApiBaseUrl(): string {
  if (typeof window === "undefined") {
    return (
      process.env.INTERNAL_API_URL ??
      process.env.NEXT_PUBLIC_API_URL ??
      "http://localhost:8000"
    );
  }
  return process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
}

let _runtimeAuthToken: string | null = null;
let _runtimeAuthUserId: string | null = null;

export function setRuntimeAuthSession(
  token: string | null,
  userId: string | null = null
): void {
  _runtimeAuthToken = token;
  _runtimeAuthUserId = userId;
  if (typeof window !== "undefined") {
    try {
      if (token && userId) {
        window.localStorage.setItem(
          "agentic_demo_auth_v1",
          JSON.stringify({ token, userId })
        );
      } else {
        window.localStorage.removeItem("agentic_demo_auth_v1");
      }
    } catch {
      // ignore storage errors
    }
  }
}

export function getRuntimeAuthSession(): {
  token: string | null;
  userId: string | null;
} {
  if (!_runtimeAuthToken && typeof window !== "undefined") {
    try {
      const raw = window.localStorage.getItem("agentic_demo_auth_v1");
      if (raw) {
        const parsed = JSON.parse(raw) as { token?: string; userId?: string };
        _runtimeAuthToken = parsed.token ?? null;
        _runtimeAuthUserId = parsed.userId ?? null;
      }
    } catch {
      // ignore parse errors
    }
  }
  return { token: _runtimeAuthToken, userId: _runtimeAuthUserId };
}

export async function apiFetch<T>(
  path: string,
  init?: RequestInit
): Promise<T> {
  const baseUrl = getApiBaseUrl().replace(/\/$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const { token } = getRuntimeAuthSession();
  const extraHeaders = (init?.headers ?? {}) as Record<string, string>;
  const authHeader: Record<string, string> =
    token && !("Authorization" in extraHeaders)
      ? { Authorization: `Bearer ${token}` }
      : {};
  const response = await fetch(`${baseUrl}${normalizedPath}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...authHeader,
      ...extraHeaders,
    },
    cache: "no-store",
  });

  const contentType = response.headers.get("content-type") ?? "";
  const body: unknown = contentType.includes("application/json")
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    throw new ApiError(
      `API request to ${normalizedPath} failed with status ${response.status}`,
      response.status,
      body
    );
  }

  return body as T;
}
