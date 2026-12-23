import type {
  AddCartItemPayload,
  AuthResponse,
  CancelOrderOut,
  CartOut,
  DietType,
  EvalTokenResponse,
  GroupMenuOut,
  GroupSessionHostOut,
  GroupSessionPublicOut,
  LoginPayload,
  OrderListOut,
  OrderPreviewOut,
  ProfilePatchPayload,
  RecommendationContext,
  SignupPayload,
  TrackOrderOut,
  UserContext,
} from "../types/api";
import { streamSSE, type SSEEvent } from "./sse";

const TOKEN_KEY = "twiggy_token";
export const API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, "") || "";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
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

  createDemoToken(): Promise<EvalTokenResponse> {
    return apiRequest<EvalTokenResponse>(
      "/api/eval/token",
      {
        method: "POST",
        body: JSON.stringify({
          city: "Bengaluru",
          diet: "veg",
          allergens: ["peanuts"],
          budget: 600,
        }),
      },
      false,
    );
  },

  me(): Promise<UserContext> {
    return apiRequest<UserContext>("/api/auth/me");
  },

  patchProfile(payload: ProfilePatchPayload): Promise<UserContext> {
    return apiRequest<UserContext>("/api/users/me", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  getCart(): Promise<CartOut> {
    return apiRequest<CartOut>("/api/cart");
  },

  addCartItem(payload: AddCartItemPayload): Promise<CartOut> {
    return apiRequest<CartOut>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  patchCartItem(itemId: string, quantity: number): Promise<CartOut> {
    return apiRequest<CartOut>(`/api/cart/items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    });
  },

  listOrders(): Promise<OrderListOut> {
    return apiRequest<OrderListOut>("/api/orders");
  },

  trackOrder(orderId: string): Promise<TrackOrderOut> {
    return apiRequest<TrackOrderOut>(`/api/orders/${orderId}`);
  },

  previewOrder(deliveryAddress?: string): Promise<OrderPreviewOut> {
    return apiRequest<OrderPreviewOut>("/api/orders/preview", {
      method: "POST",
      body: JSON.stringify(deliveryAddress ? { delivery_address: deliveryAddress } : {}),
    });
  },

  cancelOrder(orderId: string, reason = "Cancelled from UI"): Promise<CancelOrderOut> {
    return apiRequest<CancelOrderOut>(`/api/orders/${orderId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  },

  streamChat(
    message: string,
    conversationId: string | null,
    onEvent: (evt: SSEEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    return streamSSE({
      url: `${API_BASE}/api/chat`,
      method: "POST",
      headers: authHeaders(),
      body: {
        message,
        ...(conversationId ? { conversation_id: conversationId } : {}),
      },
      signal,
      onEvent,
    });
  },

  streamOrderEvents(
    orderId: string,
    onEvent: (evt: SSEEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    return streamSSE({
      url: `${API_BASE}/api/orders/${orderId}/events`,
      method: "GET",
      headers: authHeaders(),
      signal,
      onEvent,
    });
  },

  getRecommendationContext(): Promise<RecommendationContext> {
    return apiRequest<RecommendationContext>("/api/recommendations/context");
  },

  createGroupSession(): Promise<GroupSessionHostOut> {
    return apiRequest<GroupSessionHostOut>("/api/group-sessions", { method: "POST" });
  },

  getGroupSession(code: string): Promise<GroupSessionPublicOut> {
    return apiRequest<GroupSessionPublicOut>(
      `/api/group-sessions/${encodeURIComponent(code)}`,
      {},
      false,
    );
  },

  getGroupMenu(
    code: string,
    restaurantId: string,
    participantName?: string,
    includeBlocked = true,
  ): Promise<GroupMenuOut> {
    const qs = new URLSearchParams();
    if (participantName) qs.set("participant_name", participantName);
    qs.set("include_blocked", String(includeBlocked));
    return apiRequest<GroupMenuOut>(
      `/api/group-sessions/${encodeURIComponent(code)}/menu/${encodeURIComponent(restaurantId)}?${qs.toString()}`,
      {},
      false,
    );
  },

  joinGroupSession(
    code: string,
    payload: { display_name: string; diet: DietType; allergens: string[] },
  ): Promise<GroupSessionPublicOut> {
    return apiRequest<GroupSessionPublicOut>(
      `/api/group-sessions/${encodeURIComponent(code)}/join`,
      { method: "POST", body: JSON.stringify(payload) },
      false,
    );
  },

  addGroupItem(
    code: string,
    payload: { participant_name: string; restaurant_id: string; dish_id: string; quantity?: number },
  ): Promise<GroupSessionPublicOut> {
    return apiRequest<GroupSessionPublicOut>(
      `/api/group-sessions/${encodeURIComponent(code)}/items`,
      { method: "POST", body: JSON.stringify(payload) },
      false,
    );
  },

  patchGroupItem(
    code: string,
    itemId: string,
    payload: { participant_name: string; quantity: number },
  ): Promise<GroupSessionPublicOut> {
    return apiRequest<GroupSessionPublicOut>(
      `/api/group-sessions/${encodeURIComponent(code)}/items/${encodeURIComponent(itemId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
      false,
    );
  },

  closeGroupSession(code: string): Promise<{ code: string; is_active: boolean }> {
    return apiRequest<{ code: string; is_active: boolean }>(
      `/api/group-sessions/${encodeURIComponent(code)}`,
      { method: "DELETE" },
    );
  },
};
