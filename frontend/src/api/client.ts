import type {
  AuthResponse,
  CartOut,
  ChatResponse,
  LoginPayload,
  SignupPayload,
  UserContext,
} from "../types/api";

const TOKEN_KEY = "twiggy_token";
const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, "") || "";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  requireAuth = true,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (requireAuth) {
    const token = getToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.error?.message) {
        message = data.error.message;
      } else if (data?.detail) {
        message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export const api = {
  signup(payload: SignupPayload): Promise<AuthResponse> {
    return apiRequest<AuthResponse>(
      "/api/auth/signup",
      { method: "POST", body: JSON.stringify(payload) },
      false,
    );
  },

  login(payload: LoginPayload): Promise<AuthResponse> {
    return apiRequest<AuthResponse>(
      "/api/auth/login",
      { method: "POST", body: JSON.stringify(payload) },
      false,
    );
  },

  me(): Promise<UserContext> {
    return apiRequest<UserContext>("/api/auth/me");
  },

  getCart(): Promise<CartOut> {
    return apiRequest<CartOut>("/api/cart");
  },

  chat(message: string, conversationId?: string | null): Promise<ChatResponse> {
    return apiRequest<ChatResponse>("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        ...(conversationId ? { conversation_id: conversationId } : {}),
      }),
    });
  },
};
