import {
  ArrowDown,
  ArrowUp,
  Check,
  Copy,
  Flame,
  LogOut,
  Menu,
  Mic,
  MicOff,
  Pencil,
  ShoppingBag,
  Sparkles,
  Square,
  Users,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { FormEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { useNavigate } from "react-router-dom";
import { api, clearToken, getToken } from "../api/client";
import CartPanel from "../components/cart/CartPanel";
import GroupOrderModal from "../components/cart/GroupOrderModal";
import OrderPreviewCard from "../components/chat/OrderPreviewCard";
import ToolTraceCard from "../components/chat/ToolTraceCard";
import ProfileModal from "../components/modals/ProfileModal";
import LiveOrderTracker from "../components/sidebar/LiveOrderTracker";
import PastOrdersCard from "../components/sidebar/PastOrdersCard";
import { useVoiceInput } from "../hooks/useVoiceInput";
import type { ServiceableCity } from "../lib/locations";
import type {
  CartOut,
  ChatMessage,
  GroupSessionHostOut,
  GroupSessionPublicOut,
  OrderOut,
  OrderPreviewOut,
  OrderStatusMeta,
  PreviewCardStatus,
  RecommendationContext,
  ToolCallTrace,
  UsageMeta,
  UserContext,
} from "../types/api";

const STATUS_LABELS: Record<string, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Kitchen is preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

const STARTER_CARDS = [
  {
    title: "Spicy veg under ₹300",
    subtitle: "Kuch teekha masaledar veg khana hai",
    prompt: "Kuch teekha masaledar veg khana hai under 300",
  },
  {
    title: "Quickest dinner nearby",
    subtitle: "Fastest open kitchens right now",
    prompt: "Show me the fastest open restaurants delivering right now",
  },
  {
    title: "Light & mild meal",
    subtitle: "Easy comfort dishes with low spice",
    prompt: "Suggest a light, mild meal option that fits my diet",
  },
  {
    title: "Something sweet",
    subtitle: "Check Desserts availability in my city",
    prompt: "I'm craving something sweet for dessert",
  },
];

function stripThinkingTags(text: string): string {
  return text
    .replace(/<thinking>[\s\S]*?<\/thinking>/gi, "")
    .replace(/<thinking>[\s\S]*$/gi, "")
    .replace(/<\/?response\s*>/gi, "")
    .trimStart();
}

function capitalize(str: string): string {
  if (!str) return str;
  return str.charAt(0).toUpperCase() + str.slice(1);
}

export default function AppPage() {
  const navigate = useNavigate();
  const [user, setUser] = useState<UserContext | null>(null);
  const [cart, setCart] = useState<CartOut | null>(null);
  const [orders, setOrders] = useState<OrderOut[]>([]);
  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);
  const [dockTab, setDockTab] = useState<"cart" | "orders">("cart");

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [updatingItemId, setUpdatingItemId] = useState<string | null>(null);
  const [previewStatuses, setPreviewStatuses] = useState<Record<string, PreviewCardStatus>>({});

  const [toast, setToast] = useState<{ kind: "error" | "info"; text: string } | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);
  const [isNearBottom, setIsNearBottom] = useState(true);

  const [profileModalOpen, setProfileModalOpen] = useState(false);
  const [mobileDockOpen, setMobileDockOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [weatherCtx, setWeatherCtx] = useState<RecommendationContext | null>(null);

  const [groupModalOpen, setGroupModalOpen] = useState(false);
  const [groupSession, setGroupSession] = useState<
    GroupSessionHostOut | GroupSessionPublicOut | null
  >(null);
  const [groupLoading, setGroupLoading] = useState(false);
  const [groupClosing, setGroupClosing] = useState(false);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const streamAbortRef = useRef<AbortController | null>(null);
  const orderStreamsRef = useRef<Map<string, AbortController>>(new Map());
  const sendingRef = useRef(false);
  const activeConfirmingIdRef = useRef<string | null>(null);
  const seenStatusKeysRef = useRef<Set<string>>(new Set());

  const {
    sttSupported,
    listening,
    voiceError,
    startListening,
    stopListening,
    ttsSupported,
    ttsEnabled,
    setTtsEnabled,
    speak,
    stopSpeaking,
  } = useVoiceInput(
    useCallback((text: string) => {
      if (!sendingRef.current) {
        setInput(text);
      }
    }, []),
  );

  const showToast = useCallback((kind: "error" | "info", text: string) => {
    setToast({ kind, text });
    window.setTimeout(() => {
      setToast((curr) => (curr?.text === text ? null : curr));
    }, 3400);
  }, []);

  const refreshOrders = useCallback(async () => {
    try {
      const list = await api.listOrders();
      setOrders(list.items);
      setActiveOrderId((prev) => {
        if (prev) return prev;
        const active = list.items.find(
          (o) => !["DELIVERED", "CANCELLED"].includes(o.status),
        );
        return active?.order_id ?? list.items[0]?.order_id ?? null;
      });
    } catch {
      // ignore transient refresh error
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function loadInitial() {
      try {
        const [me, initialCart, orderList] = await Promise.all([
          api.me(),
          api.getCart(),
          api.listOrders(),
        ]);
        if (cancelled) return;
        setUser(me);
        setCart(initialCart);
        setOrders(orderList.items);
        const active = orderList.items.find(
          (o) => !["DELIVERED", "CANCELLED"].includes(o.status),
        );
        setActiveOrderId(active?.order_id ?? orderList.items[0]?.order_id ?? null);
      } catch {
        clearToken();
        navigate("/login", { replace: true });
      }
    }
    loadInitial();
    return () => {
      cancelled = true;
      streamAbortRef.current?.abort();
      orderStreamsRef.current.forEach((ctrl) => ctrl.abort());
      orderStreamsRef.current.clear();
    };
  }, [navigate]);

  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    api
      .getRecommendationContext()
      .then((ctx) => {
        if (!cancelled) setWeatherCtx(ctx);
      })
      .catch(() => {
        // optional weather pill
      });
    return () => {
      cancelled = true;
    };
  }, [user?.city, user?.diet]);

  useEffect(() => {
    if (!groupSession?.is_active) return;
    const code = groupSession.code;
    const timer = window.setInterval(() => {
      api
        .getGroupSession(code)
        .then((latest) => {
          setGroupSession(latest);
          setCart(latest.cart);
        })
        .catch(() => {
          // ignore transient poll error
        });
    }, 4000);
    return () => window.clearInterval(timer);
  }, [groupSession?.code, groupSession?.is_active]);

  useEffect(() => {
    if (voiceError) {
      showToast("error", voiceError);
    }
  }, [voiceError, showToast]);

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const el = scrollContainerRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
  }, []);

  const handleChatScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    setIsNearBottom(distance < 96);
  }, []);

  useEffect(() => {
    if (isNearBottom) {
      scrollToBottom("smooth");
    }
  }, [messages, sending, isNearBottom, scrollToBottom]);

  const hasActiveOrder = useMemo(
    () => orders.some((o) => !["DELIVERED", "CANCELLED"].includes(o.status)),
    [orders],
  );

  const cartItemCount = useMemo(
    () => (cart && !cart.is_empty ? cart.items.reduce((acc, i) => acc + i.quantity, 0) : 0),
    [cart],
  );

  const cartTotalInr = useMemo(
    () => (cart && !cart.is_empty ? cart.total_inr : 0),
    [cart],
  );

  const hasActivePreview = useMemo(() => {
    const lastNonStatus = [...messages].reverse().find((m) => m.role !== "status");
    const previewId = lastNonStatus?.role === "assistant" ? lastNonStatus.preview?.confirmation_id : null;
    return Boolean(previewId && previewStatuses[previewId] === "active");
  }, [messages, previewStatuses]);

  const quickChips = useMemo(() => {
    if (hasActivePreview) {
      return ["Yes, confirm order", "Change quantity"];
    }
    if (cart && !cart.is_empty) {
      return ["Preview my order", "Make it two", "Swap for less spicy"];
    }
    if (user?.diet === "nonveg") {
      return ["Spicy biryani under ₹350", "Fastest open nearby", "Best rated dinner"];
    }
    if (user?.diet === "eggetarian") {
      return ["Egg curry under ₹300", "Fastest open nearby", "Spicy veg dinner"];
    }
    if (user?.diet === "jain") {
      return ["Jain lunch options", "Mild Jain meal under ₹350", "Fastest open nearby"];
    }
    return ["Spicy veg under ₹300", "Fastest open nearby", "Jain lunch options"];
  }, [hasActivePreview, cart, user?.diet]);

  const handleStatusTransition = useCallback((meta: OrderStatusMeta) => {
    if (meta.status === "PLACED") return;
    const dedupKey = `${meta.order_id}:${meta.status}`;
    if (seenStatusKeysRef.current.has(dedupKey)) return;
    seenStatusKeysRef.current.add(dedupKey);

    const shortId = meta.order_id.slice(0, 6);
    const label = STATUS_LABELS[meta.status] ?? meta.status.replace(/_/g, " ");
    const etaPart =
      typeof meta.remaining_eta_mins === "number" &&
      meta.remaining_eta_mins > 0 &&
      meta.status !== "DELIVERED" &&
      meta.status !== "CANCELLED"
        ? ` · ~${meta.remaining_eta_mins} min left`
        : "";
    setMessages((prev) => [
      ...prev,
      {
        id: `status-${dedupKey}-${Date.now()}`,
        role: "status",
        content: `Order #${shortId} · ${label}${etaPart}`,
        status_meta: meta,
      },
    ]);
  }, []);

  const subscribeOrderStream = useCallback(
    (orderId: string) => {
      if (!orderId || orderStreamsRef.current.has(orderId)) return;
      const controller = new AbortController();
      orderStreamsRef.current.set(orderId, controller);

      api
        .streamOrderEvents(
          orderId,
          (evt) => {
            if (evt.event !== "status_update" || !evt.data || typeof evt.data !== "object") {
              return;
            }
            const payload = evt.data as { status?: string; remaining_eta_mins?: number };
            if (!payload.status) return;
            void refreshOrders();
            handleStatusTransition({
              order_id: orderId,
              status: payload.status,
              remaining_eta_mins:
                typeof payload.remaining_eta_mins === "number"
                  ? payload.remaining_eta_mins
                  : undefined,
            });
            if (payload.status === "DELIVERED" || payload.status === "CANCELLED") {
              controller.abort();
              orderStreamsRef.current.delete(orderId);
            }
          },
          controller.signal,
        )
        .catch(() => {
          // stream aborted or closed
        })
        .finally(() => {
          if (orderStreamsRef.current.get(orderId) === controller) {
            orderStreamsRef.current.delete(orderId);
          }
        });
    },
    [handleStatusTransition, refreshOrders],
  );

  useEffect(() => {
    for (const o of orders) {
      if (!["DELIVERED", "CANCELLED"].includes(o.status)) {
        subscribeOrderStream(o.order_id);
      }
    }
  }, [orders, subscribeOrderStream]);

  function handleLogout() {
    streamAbortRef.current?.abort();
    orderStreamsRef.current.forEach((ctrl) => ctrl.abort());
    orderStreamsRef.current.clear();
    clearToken();
    navigate("/login", { replace: true });
  }

  function handleStopStream() {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    sendingRef.current = false;
    setSending(false);
  }

  async function handleCopyToken() {
    const token = getToken();
    if (!token) return;
    try {
      await navigator.clipboard.writeText(token);
      setCopiedToken(true);
      showToast("info", "MCP Bearer token copied.");
      setTimeout(() => setCopiedToken(false), 1800);
    } catch {
      showToast("error", "Could not copy MCP token.");
    }
  }

  async function handleOpenGroupOrder() {
    setGroupModalOpen(true);
    setGroupLoading(true);
    try {
      const session = await api.createGroupSession();
      setGroupSession(session);
      setCart(session.cart);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Could not start group order.");
      setGroupModalOpen(false);
    } finally {
      setGroupLoading(false);
    }
  }

  async function handleEndGroupSession() {
    if (!groupSession || groupClosing) return;
    setGroupClosing(true);
    try {
      await api.closeGroupSession(groupSession.code);
      setGroupSession(null);
      setGroupModalOpen(false);
      showToast("info", "Group order session closed.");
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Failed to close group session.");
    } finally {
      setGroupClosing(false);
    }
  }

  async function handleQuantityChange(itemId: string, nextQty: number) {
    setUpdatingItemId(itemId);
    try {
      const updated = await api.patchCartItem(itemId, nextQty);
      setCart(updated);
      setPreviewStatuses((prev) => {
        let changed = false;
        const next: Record<string, PreviewCardStatus> = {};
        for (const [k, v] of Object.entries(prev)) {
          if (v === "active" || v === "submitting") {
            next[k] = "outdated";
            changed = true;
          } else {
            next[k] = v;
          }
        }
        return changed ? next : prev;
      });
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Failed to update cart item.");
    } finally {
      setUpdatingItemId(null);
    }
  }

  async function handleSaveAddress(nextCity: ServiceableCity, nextAddress: string) {
    const updated = await api.patchProfile({
      city: nextCity,
      address: nextAddress.trim(),
    });
    setUser(updated);
    showToast("info", `Delivery address updated to ${nextCity}.`);
  }

  function handleConfirmPreview(confirmationId: string) {
    if (sending || sendingRef.current) return;
    const status = previewStatuses[confirmationId] ?? "active";
    if (status !== "active") return;
    activeConfirmingIdRef.current = confirmationId;
    setPreviewStatuses((prev) => ({ ...prev, [confirmationId]: "submitting" }));
    void sendMessage("Yes, confirm");
  }

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending || sendingRef.current) return;

    streamAbortRef.current?.abort();
    const controller = new AbortController();
    streamAbortRef.current = controller;

    sendingRef.current = true;
    setInput("");
    setSending(true);
    setIsNearBottom(true);

    const userMsgId = `u-${Date.now()}`;
    const assistantMsgId = `a-${Date.now() + 1}`;
    let accumulatedReply = "";
    let placedInTurn = false;
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: trimmed },
      {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        tool_calls: [],
        active_tools: [],
        preview: null,
        isStreaming: true,
      },
    ]);

    try {
      await api.streamChat(
        trimmed,
        conversationId,
        (evt) => {
          const data = (evt.data ?? {}) as Record<string, unknown>;
          if (evt.event === "session" && typeof data.conversation_id === "string") {
            setConversationId(data.conversation_id);
          } else if (evt.event === "tool_start" && typeof data.tool === "string") {
            const toolName = data.tool;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, active_tools: [...(m.active_tools || []), toolName] }
                  : m,
              ),
            );
          } else if (evt.event === "token" && typeof data.delta === "string") {
            const delta = data.delta;
            accumulatedReply += delta;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: m.content + delta } : m,
              ),
            );
          } else if (evt.event === "tool_end") {
            const toolName = String(data.tool || "tool");
            const traceKind =
              data.kind === "guardrail" || data.kind === "internal_retry" || data.kind === "tool"
                ? data.kind
                : undefined;
            const isInternal = Boolean(data.internal) || traceKind === "internal_retry";
            const trace: ToolCallTrace = {
              name: toolName,
              args: (data.args as Record<string, unknown>) || {},
              status: String(data.status || "ok"),
              kind: traceKind,
              internal: isInternal,
              latency_ms: Number(data.latency_ms || 0),
              injections_sanitized: Number(data.injections_sanitized || 0),
              error: typeof data.error === "string" ? data.error : null,
            };
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== assistantMsgId) return m;
                const nextActive = (m.active_tools || []).slice();
                const idx = nextActive.indexOf(toolName);
                if (idx >= 0) nextActive.splice(idx, 1);
                return {
                  ...m,
                  active_tools: nextActive,
                  tool_calls: isInternal ? (m.tool_calls || []) : [...(m.tool_calls || []), trace],
                };
              }),
            );
          } else if (evt.event === "cart_updated" && data.cart) {
            setCart(data.cart as CartOut);
            if (!placedInTurn) {
              setPreviewStatuses((prev) => {
                let changed = false;
                const next: Record<string, PreviewCardStatus> = {};
                for (const [k, v] of Object.entries(prev)) {
                  if (v === "active" || v === "submitting") {
                    next[k] = "outdated";
                    changed = true;
                  } else {
                    next[k] = v;
                  }
                }
                return changed ? next : prev;
              });
            }
          } else if (evt.event === "preview_ready") {
            const preview = evt.data as OrderPreviewOut;
            setPreviewStatuses((prev) => {
              const next: Record<string, PreviewCardStatus> = {};
              for (const [k, v] of Object.entries(prev)) {
                next[k] =
                  k !== preview.confirmation_id && (v === "active" || v === "submitting")
                    ? "outdated"
                    : v;
              }
              if (next[preview.confirmation_id] !== "placed") {
                next[preview.confirmation_id] = "active";
              }
              return next;
            });
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantMsgId ? { ...m, preview } : m)),
            );
          } else if (evt.event === "order_placed" && typeof data.order_id === "string") {
            const newOrderId = data.order_id;
            placedInTurn = true;
            const targetConfId = activeConfirmingIdRef.current;
            activeConfirmingIdRef.current = null;
            setPreviewStatuses((prev) => {
              const next: Record<string, PreviewCardStatus> = { ...prev };
              let markedTarget = false;
              if (targetConfId && next[targetConfId] !== undefined) {
                next[targetConfId] = "placed";
                markedTarget = true;
              }
              for (const [k, v] of Object.entries(next)) {
                if (k === targetConfId) continue;
                if (v === "submitting" || v === "active") {
                  next[k] = markedTarget ? "outdated" : "placed";
                  markedTarget = true;
                }
              }
              return next;
            });
            setActiveOrderId(newOrderId);
            setDockTab("orders");
            subscribeOrderStream(newOrderId);
            void refreshOrders();
          } else if (evt.event === "done") {
            const usage = (data.usage as UsageMeta) || null;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, isStreaming: false, active_tools: [], usage }
                  : m,
              ),
            );
            if (accumulatedReply) {
              speak(stripThinkingTags(accumulatedReply));
            }
          } else if (evt.event === "error") {
            const errMsg = String(data.message || "Genie encountered an error.");
            showToast("error", errMsg);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      isStreaming: false,
                      active_tools: [],
                      content: m.content || `Sorry, I couldn't complete that request: ${errMsg}`,
                    }
                  : m,
              ),
            );
          }
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        showToast("error", err instanceof Error ? err.message : "Failed to reach Genie");
      }
    } finally {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantMsgId ? { ...m, isStreaming: false, active_tools: [] } : m,
        ),
      );
      activeConfirmingIdRef.current = null;
      setPreviewStatuses((prev) => {
        let changed = false;
        const next: Record<string, PreviewCardStatus> = {};
        for (const [k, v] of Object.entries(prev)) {
          if (v === "submitting") {
            next[k] = "active";
            changed = true;
          } else {
            next[k] = v;
          }
        }
        return changed ? next : prev;
      });
      sendingRef.current = false;
      setSending(false);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (sending || sendingRef.current) return;
    if (listening) stopListening();
    void sendMessage(input);
  }

  function handleInputKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" && (sending || sendingRef.current)) {
      e.preventDefault();
    }
  }

  const allergenSummary = user?.allergens.length
    ? `No ${user.allergens.map((a) => a.replace("_", " ")).join(", ")}`
    : "No allergens";

  const shortWeatherLabel = weatherCtx
    ? `${weatherCtx.emoji ? `${weatherCtx.emoji} ` : ""}${
        weatherCtx.temp_c != null ? `${Math.round(weatherCtx.temp_c)}°C · ` : ""
      }${weatherCtx.meal_slot}`
    : null;

  const firstName = user?.name?.split(" ")[0] ?? "";
  const userInitial = (user?.name?.[0] ?? "U").toUpperCase();

  return (
    <div className="h-[100dvh] w-full overflow-hidden flex flex-col bg-[#FAF8F4] text-[#1C1917]">
      {/* Toast Notification */}
      {toast && (
        <div
          className={`fixed top-16 left-1/2 -translate-x-1/2 z-50 flex items-center gap-2.5 rounded-full border px-4 py-2 text-xs font-medium shadow-[0_8px_24px_rgba(28,25,23,0.12)] max-w-[calc(100vw-2rem)] ${
            toast.kind === "error"
              ? "bg-[#FEF2F2] border-[#C83232]/25 text-[#C83232]"
              : "bg-[#1C1917] border-[#1C1917] text-[#FAF8F4]"
          }`}
        >
          <span className="break-words">{toast.text}</span>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="opacity-70 hover:opacity-100 cursor-pointer shrink-0"
            aria-label="Dismiss notification"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Calm Minimal Top Navbar */}
      <header className="h-14 shrink-0 bg-[#FAF8F4]/90 backdrop-blur-md border-b border-[#E6E1D6] px-3 sm:px-6 flex items-center justify-between gap-2 sm:gap-4">
        {/* Left: Wordmark */}
        <div className="flex items-center gap-2 shrink-0 min-w-0">
          <div className="w-7 h-7 rounded-full bg-[#FDF0EC] border border-[#D94E2A]/20 text-[#D94E2A] flex items-center justify-center shrink-0">
            <Flame className="w-3.5 h-3.5" strokeWidth={2.2} />
          </div>
          <span className="font-display text-[17px] sm:text-[19px] font-semibold text-[#1C1917] tracking-[-0.015em] whitespace-nowrap">
            Twiggy Genie
          </span>
        </div>

        {/* Center: Desktop Profile Guardrails Pill + Weather/Meal Pill */}
        <div className="hidden lg:flex items-center gap-2 min-w-0">
          {user && (
            <button
              type="button"
              onClick={() => setProfileModalOpen(true)}
              className="inline-flex items-center gap-2 bg-white border border-[#E6E1D6] hover:border-[#D94E2A]/40 rounded-full px-3.5 py-1.5 text-xs font-medium text-[#1C1917] transition cursor-pointer max-w-[420px]"
              title="Edit city, address, diet, allergens, and budget"
            >
              <span className="truncate num-tabular">
                {user.city}
                <span className="text-[#A8A29E] mx-1.5">·</span>
                {capitalize(user.diet)}
                <span className="text-[#A8A29E] mx-1.5">·</span>
                <span className={user.allergens.length > 0 ? "text-[#C83232]" : "text-[#57534E]"}>
                  {allergenSummary}
                </span>
                <span className="text-[#A8A29E] mx-1.5">·</span>₹{user.default_budget}
              </span>
              <Pencil className="w-3 h-3 text-[#A8A29E] shrink-0" />
            </button>
          )}

          {weatherCtx && shortWeatherLabel && (
            <button
              type="button"
              disabled={sending}
              onClick={() => void sendMessage(weatherCtx.suggestion_prompt)}
              className="inline-flex items-center gap-1.5 bg-white/75 hover:bg-white border border-[#E6E1D6] hover:border-[#D94E2A]/40 rounded-full px-3 py-1.5 text-xs text-[#57534E] hover:text-[#1C1917] transition disabled:opacity-50 cursor-pointer shrink-0 num-tabular"
              title={weatherCtx.suggestion_prompt}
            >
              {shortWeatherLabel}
            </button>
          )}
        </div>

        {/* Right: Mobile Cart + Menu OR Desktop Controls */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {/* Mobile Cart Drawer Trigger */}
          <button
            type="button"
            onClick={() => {
              setDockTab("cart");
              setMobileDockOpen(true);
            }}
            className="lg:hidden inline-flex items-center gap-1.5 min-h-[40px] rounded-full border border-[#E6E1D6] bg-white px-3 text-xs font-semibold text-[#1C1917] cursor-pointer num-tabular shrink-0"
            aria-label="Open cart and orders"
          >
            <ShoppingBag className="w-3.5 h-3.5 text-[#D94E2A]" />
            {cartItemCount > 0 ? (
              <span>
                {cartItemCount} · ₹{cartTotalInr}
              </span>
            ) : (
              <span>Cart</span>
            )}
            {hasActiveOrder && (
              <span className="w-2 h-2 rounded-full bg-[#1F7A4C] shrink-0" />
            )}
          </button>

          {/* Mobile Actions Drawer Trigger */}
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            className="lg:hidden inline-flex items-center justify-center w-10 h-10 rounded-full border border-[#E6E1D6] bg-white text-[#57534E] hover:text-[#1C1917] cursor-pointer shrink-0"
            aria-label="Open menu"
          >
            <Menu className="w-4 h-4" />
          </button>

          {/* Desktop Controls */}
          <button
            type="button"
            onClick={() => void handleOpenGroupOrder()}
            className={`hidden lg:inline-flex items-center gap-1.5 text-xs font-medium rounded-full border px-3 py-1.5 transition cursor-pointer ${
              groupSession?.is_active
                ? "bg-[#FDF0EC] border-[#D94E2A]/35 text-[#D94E2A]"
                : "bg-white border-[#E6E1D6] text-[#57534E] hover:text-[#1C1917] hover:border-[#D6CFC2]"
            }`}
            title="Start or manage a shared group order"
          >
            <Users className="w-3.5 h-3.5" />
            <span>Group Order</span>
            {groupSession?.is_active && groupSession.participants.length > 0 && (
              <span className="text-[10px] font-semibold bg-[#D94E2A] text-white rounded-full px-1.5 leading-4 num-tabular">
                {groupSession.participants.length}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={handleCopyToken}
            className="hidden lg:inline-flex items-center justify-center w-8 h-8 rounded-full bg-white border border-[#E6E1D6] text-[#57534E] hover:text-[#1C1917] hover:border-[#D6CFC2] transition cursor-pointer"
            title="Copy MCP Bearer Token for Cursor / Inspector"
            aria-label="Copy MCP Bearer Token"
          >
            {copiedToken ? (
              <Check className="w-3.5 h-3.5 text-[#1F7A4C]" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )}
          </button>

          <div className="hidden lg:flex items-center gap-2 pl-1.5 border-l border-[#E6E1D6]">
            <span
              className="w-7 h-7 rounded-full bg-[#F2EFE9] border border-[#E6E1D6] text-[11px] font-semibold text-[#1C1917] flex items-center justify-center"
              title={user?.email}
            >
              {userInitial}
            </span>
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center justify-center w-8 h-8 rounded-full text-[#57534E] hover:text-[#C83232] hover:bg-[#FEF2F2] transition cursor-pointer"
              title="Log out"
              aria-label="Log out"
            >
              <LogOut className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </header>

      {/* Main Calm 2-Pane Split */}
      <main className="flex-1 min-h-0 flex overflow-hidden">
        {/* LEFT: Open Parchment Genie Chat Canvas */}
        <section className="flex-1 min-w-0 min-h-0 flex flex-col bg-[#FAF8F4] relative">
          <div
            ref={scrollContainerRef}
            onScroll={handleChatScroll}
            className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-3.5 sm:px-6 py-4 sm:py-6"
          >
            <div className="max-w-[680px] w-full mx-auto space-y-5 sm:space-y-6">
              {messages.length === 0 && (
                <div className="pt-6 sm:pt-12 pb-6 space-y-6 sm:space-y-8">
                  <div className="text-center space-y-2.5">
                    <div className="w-10 h-10 rounded-full bg-[#FDF0EC] border border-[#D94E2A]/15 text-[#D94E2A] flex items-center justify-center mx-auto mb-3">
                      {/* <Sparkles className="w-4 h-4" /> */}
                    </div>
                    <h1 className="font-display text-3xl sm:text-[34px] font-semibold text-[#1C1917] tracking-[-0.02em] leading-tight">
                      What are you craving today{firstName ? `, ${firstName}` : ""}?
                    </h1>
                    <p className="text-sm text-[#57534E]">
                      Filtered for{" "}
                      <span className="font-medium text-[#1F7A4C]">
                        {user ? capitalize(user.diet) : "your diet"}
                      </span>{" "}
                      in {user?.city ?? "your city"}
                      {user?.allergens.length ? ` · ${allergenSummary}` : ""}
                    </p>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {STARTER_CARDS.map((card) => (
                      <button
                        key={card.title}
                        type="button"
                        disabled={sending}
                        onClick={() => void sendMessage(card.prompt)}
                        className="text-left rounded-2xl bg-white border border-[#E6E1D6] hover:border-[#D94E2A]/45 px-4 py-3.5 shadow-[0_1px_3px_rgba(28,25,23,0.03)] hover:shadow-[0_4px_16px_rgba(28,25,23,0.05)] transition cursor-pointer disabled:opacity-50"
                      >
                        <p className="text-sm font-medium text-[#1C1917]">{card.title}</p>
                        <p className="text-xs text-[#A8A29E] mt-0.5">{card.subtitle}</p>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {messages.map((msg) => {
                if (msg.role === "status") {
                  return (
                    <div key={msg.id} className="flex justify-center">
                      <button
                        type="button"
                        onClick={() => setDockTab("orders")}
                        className="inline-flex items-center gap-2 bg-white border border-[#E6E1D6] hover:border-[#1F7A4C]/40 rounded-full px-3.5 py-1 text-xs text-[#57534E] shadow-xs transition cursor-pointer"
                      >
                        <span className="w-1.5 h-1.5 rounded-full bg-[#1F7A4C]" />
                        <span>{msg.content}</span>
                      </button>
                    </div>
                  );
                }

                const cleanContent =
                  msg.role === "assistant" ? stripThinkingTags(msg.content) : msg.content;
                const runningTools = msg.active_tools || [];

                if (msg.role === "user") {
                  return (
                    <div key={msg.id} className="flex justify-end">
                      <div className="bg-[#F2EFE9] text-[#1C1917] rounded-2xl rounded-tr-sm px-4 py-2.5 max-w-[80%] text-[15px] leading-[1.55] whitespace-pre-wrap">
                        {cleanContent}
                      </div>
                    </div>
                  );
                }

                return (
                  <div key={msg.id} className="flex items-start gap-3">
                    <span className="w-7 h-7 rounded-full bg-white border border-[#E6E1D6] text-[10px] font-semibold text-[#57534E] flex items-center justify-center shrink-0 mt-0.5 tracking-tight">
                      TG
                    </span>
                    <div className="flex-1 min-w-0">
                      {/* Single Collapsed MCP Telemetry Row */}
                      {msg.tool_calls && msg.tool_calls.length > 0 && (
                        <ToolTraceCard traces={msg.tool_calls} usage={msg.usage} />
                      )}

                      {/* Shimmer while MCP tools execute */}
                      {runningTools.length > 0 && (
                        <div className="mb-3 rounded-2xl bg-white border border-[#E6E1D6] p-3.5 space-y-2 max-w-md">
                          <p className="text-[11px] text-[#57534E] font-mono-tech">
                            Running {runningTools.join(", ")}...
                          </p>
                          <div className="h-2.5 w-3/4 rounded-full animate-shimmer" />
                          <div className="h-2.5 w-1/2 rounded-full animate-shimmer" />
                        </div>
                      )}

                      {/* Open Assistant Prose directly on parchment */}
                      {(cleanContent || (msg.isStreaming && runningTools.length === 0)) && (
                        <div className="text-[15px] leading-[1.65] text-[#1C1917]">
                          {cleanContent ? (
                            <ReactMarkdown
                              components={{
                                p: ({ children }) => <p className="mb-3 last:mb-0">{children}</p>,
                                ul: ({ children }) => (
                                  <ul className="list-disc pl-5 mb-3 last:mb-0 space-y-1.5 marker:text-[#A8A29E]">
                                    {children}
                                  </ul>
                                ),
                                ol: ({ children }) => (
                                  <ol className="list-decimal pl-5 mb-3 last:mb-0 space-y-1.5 marker:text-[#A8A29E]">
                                    {children}
                                  </ol>
                                ),
                                li: ({ children }) => <li className="pl-0.5">{children}</li>,
                                strong: ({ children }) => (
                                  <strong className="font-semibold text-[#1C1917]">{children}</strong>
                                ),
                                h1: ({ children }) => (
                                  <h1 className="font-display text-lg font-semibold mb-2 mt-1">
                                    {children}
                                  </h1>
                                ),
                                h2: ({ children }) => (
                                  <h2 className="font-display text-base font-semibold mb-1.5 mt-1">
                                    {children}
                                  </h2>
                                ),
                                h3: ({ children }) => (
                                  <h3 className="text-[15px] font-semibold mb-1">{children}</h3>
                                ),
                                code: ({ children }) => (
                                  <code className="font-mono-tech text-[12px] bg-[#F2EFE9] text-[#1C1917] px-1.5 py-0.5 rounded-md">
                                    {children}
                                  </code>
                                ),
                                a: ({ href, children }) => (
                                  <a
                                    href={href}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="text-[#D94E2A] underline underline-offset-2 hover:text-[#C0401E]"
                                  >
                                    {children}
                                  </a>
                                ),
                              }}
                            >
                              {cleanContent}
                            </ReactMarkdown>
                          ) : (
                            <span className="inline-flex items-center gap-2 text-[#A8A29E] text-sm">
                              <span className="w-1.5 h-1.5 rounded-full bg-[#D94E2A] animate-pulse" />
                              Thinking...
                            </span>
                          )}
                        </div>
                      )}

                      {/* Order Preview Receipt Card */}
                      {msg.preview && (
                        <OrderPreviewCard
                          preview={msg.preview}
                          status={previewStatuses[msg.preview.confirmation_id] ?? "active"}
                          userCity={user?.city}
                          savedAddress={user?.address}
                          onSaveAddress={handleSaveAddress}
                          disabled={sending}
                          onConfirm={() => handleConfirmPreview(msg.preview!.confirmation_id)}
                          onEditAddress={() => setProfileModalOpen(true)}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Floating "Jump to latest" pill */}
          {!isNearBottom && (
            <button
              type="button"
              onClick={() => {
                setIsNearBottom(true);
                scrollToBottom("smooth");
              }}
              className="absolute bottom-32 left-1/2 -translate-x-1/2 z-20 inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full bg-[#1C1917] text-[#FAF8F4] text-xs font-medium shadow-md hover:bg-[#292524] transition cursor-pointer"
            >
              <span>Jump to latest</span>
              <ArrowDown className="w-3.5 h-3.5" />
            </button>
          )}

          {/* Floating Pinned Bottom Composer */}
          <div className="shrink-0 px-3 sm:px-6 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-2 sm:pt-3 bg-gradient-to-t from-[#FAF8F4] via-[#FAF8F4] to-transparent">
            <div className="max-w-[680px] mx-auto space-y-2">
              <div className="flex gap-1.5 overflow-x-auto pb-0.5">
                {quickChips.slice(0, 3).map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    disabled={sending}
                    onClick={() => void sendMessage(chip)}
                    className="shrink-0 min-h-[34px] bg-white/85 hover:bg-white border border-[#E6E1D6] hover:border-[#D94E2A]/50 rounded-full text-xs text-[#57534E] hover:text-[#1C1917] px-3 py-1 transition disabled:opacity-45 cursor-pointer whitespace-nowrap"
                  >
                    {chip}
                  </button>
                ))}
              </div>

              <form
                onSubmit={handleSubmit}
                className="bg-white border border-[#E6E1D6] focus-within:border-[#D94E2A]/60 rounded-2xl shadow-[0_6px_24px_rgba(28,25,23,0.06)] p-1.5 pl-2 flex items-center gap-1 transition"
              >
                {sttSupported ? (
                  <button
                    type="button"
                    disabled={sending}
                    onClick={listening ? stopListening : startListening}
                    title={listening ? "Stop voice input" : "Voice order (en-IN)"}
                    aria-label={listening ? "Stop voice input" : "Start voice input"}
                    className={`inline-flex items-center justify-center w-11 h-11 rounded-full transition cursor-pointer disabled:opacity-40 shrink-0 ${
                      listening
                        ? "bg-[#D94E2A] text-white animate-pulse"
                        : "text-[#A8A29E] hover:text-[#1C1917] hover:bg-[#F2EFE9]"
                    }`}
                  >
                    {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled
                    title="Voice input not supported in this browser"
                    aria-label="Voice input unavailable"
                    className="inline-flex items-center justify-center w-11 h-11 rounded-full text-[#D6CFC2] cursor-not-allowed shrink-0"
                  >
                    <MicOff className="w-4 h-4" />
                  </button>
                )}

                {ttsSupported && (
                  <button
                    type="button"
                    onClick={() => {
                      const next = !ttsEnabled;
                      setTtsEnabled(next);
                      if (!next) stopSpeaking();
                    }}
                    title={ttsEnabled ? "Mute Genie voice replies" : "Read replies aloud"}
                    aria-label={ttsEnabled ? "Mute voice replies" : "Enable voice replies"}
                    className={`hidden sm:inline-flex items-center justify-center w-10 h-10 rounded-full transition cursor-pointer shrink-0 ${
                      ttsEnabled
                        ? "text-[#1F7A4C] bg-[#ECF7F0]"
                        : "text-[#A8A29E] hover:text-[#1C1917] hover:bg-[#F2EFE9]"
                    }`}
                  >
                    {ttsEnabled ? (
                      <Volume2 className="w-4 h-4" />
                    ) : (
                      <VolumeX className="w-4 h-4" />
                    )}
                  </button>
                )}

                <input
                  ref={inputRef}
                  type="text"
                  autoFocus
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={handleInputKeyDown}
                  placeholder={listening ? "Listening..." : "Ask Genie for a meal, menu, or swap..."}
                  disabled={sending}
                  className="flex-1 min-w-0 bg-transparent border-0 px-2 py-2 text-base sm:text-[15px] text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none disabled:opacity-60"
                />

                {sending ? (
                  <button
                    type="button"
                    onClick={handleStopStream}
                    title="Stop response"
                    aria-label="Stop response"
                    className="inline-flex items-center justify-center w-11 h-11 rounded-full bg-[#1C1917] hover:bg-[#292524] text-white transition cursor-pointer shrink-0"
                  >
                    <Square className="w-3.5 h-3.5 fill-white" />
                  </button>
                ) : (
                  <button
                    type="submit"
                    disabled={!input.trim()}
                    title="Send message"
                    aria-label="Send message"
                    className="inline-flex items-center justify-center w-11 h-11 rounded-full bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-35 text-white transition cursor-pointer shrink-0"
                  >
                    <ArrowUp className="w-4 h-4" strokeWidth={2.25} />
                  </button>
                )}
              </form>
            </div>
          </div>
        </section>

        {/* RIGHT: Clean White Order Dock */}
        <aside className="hidden lg:flex w-[360px] xl:w-[400px] shrink-0 bg-white border-l border-[#E6E1D6] flex-col min-h-0">
          {/* Pinned Segmented Tabs Header */}
          <div className="shrink-0 p-3 border-b border-[#E6E1D6]">
            <div className="bg-[#F2EFE9] p-1 rounded-xl grid grid-cols-2 gap-1">
              <button
                type="button"
                onClick={() => setDockTab("cart")}
                className={`py-2 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 transition cursor-pointer ${
                  dockTab === "cart"
                    ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                    : "text-[#57534E] hover:text-[#1C1917]"
                }`}
              >
                <span>Cart</span>
                {cartItemCount > 0 && (
                  <span className="text-[10px] font-semibold px-1.5 py-0.2 rounded-full bg-[#FDF0EC] text-[#D94E2A] num-tabular">
                    {cartItemCount}
                  </span>
                )}
              </button>

              <button
                type="button"
                onClick={() => setDockTab("orders")}
                className={`py-2 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 transition cursor-pointer ${
                  dockTab === "orders"
                    ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                    : "text-[#57534E] hover:text-[#1C1917]"
                }`}
              >
                <span>Orders</span>
                {hasActiveOrder && (
                  <span className="relative flex h-2 w-2">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#1F7A4C] opacity-75" />
                    <span className="relative inline-flex rounded-full h-2 w-2 bg-[#1F7A4C]" />
                  </span>
                )}
              </button>
            </div>
          </div>

          {dockTab === "cart" ? (
            <CartPanel
              cart={cart}
              updatingItemId={updatingItemId}
              chatBusy={sending}
              hostName={user?.name}
              city={user?.city}
              deliveryAddress={user?.address}
              onEditAddress={() => setProfileModalOpen(true)}
              perPersonSplit={groupSession?.per_person_split}
              isGroupActive={Boolean(groupSession?.is_active)}
              onChangeQuantity={(id, nextQty) => void handleQuantityChange(id, nextQty)}
              onPreviewOrder={() => void sendMessage("Preview my order")}
            />
          ) : (
            <div className="flex-1 min-h-0 overflow-y-auto p-4 space-y-5">
              <LiveOrderTracker
                orderId={activeOrderId}
                onOrderStatusChange={refreshOrders}
                onStatusTransition={handleStatusTransition}
              />
              <PastOrdersCard
                orders={orders}
                disabled={sending}
                onReorder={(prompt) => {
                  setDockTab("cart");
                  void sendMessage(prompt);
                }}
                onSelectTrack={(id) => setActiveOrderId(id)}
              />
            </div>
          )}
        </aside>
      </main>

      {/* Mobile Cart & Orders Slide-Over Drawer */}
      {mobileDockOpen && (
        <div
          className="lg:hidden fixed inset-0 z-40 bg-[#1C1917]/35 backdrop-blur-[2px] flex justify-end"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileDockOpen(false);
          }}
        >
          <div className="w-full max-w-[380px] h-[100dvh] bg-white border-l border-[#E6E1D6] flex flex-col shadow-2xl">
            <div className="shrink-0 px-3 py-3 border-b border-[#E6E1D6] flex items-center gap-2">
              <div className="flex-1 bg-[#F2EFE9] p-1 rounded-xl grid grid-cols-2 gap-1">
                <button
                  type="button"
                  onClick={() => setDockTab("cart")}
                  className={`min-h-[38px] py-1.5 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 cursor-pointer ${
                    dockTab === "cart"
                      ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                      : "text-[#57534E]"
                  }`}
                >
                  <span>Cart</span>
                  {cartItemCount > 0 && (
                    <span className="text-[10px] font-semibold px-1.5 rounded-full bg-[#FDF0EC] text-[#D94E2A] num-tabular">
                      {cartItemCount}
                    </span>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setDockTab("orders")}
                  className={`min-h-[38px] py-1.5 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 cursor-pointer ${
                    dockTab === "orders"
                      ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                      : "text-[#57534E]"
                  }`}
                >
                  <span>Orders</span>
                  {hasActiveOrder && (
                    <span className="w-2 h-2 rounded-full bg-[#1F7A4C]" />
                  )}
                </button>
              </div>
              <button
                type="button"
                onClick={() => setMobileDockOpen(false)}
                className="w-10 h-10 flex items-center justify-center rounded-full text-[#57534E] hover:bg-[#F2EFE9] cursor-pointer shrink-0"
                aria-label="Close cart drawer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {dockTab === "cart" ? (
              <CartPanel
                cart={cart}
                updatingItemId={updatingItemId}
                chatBusy={sending}
                hostName={user?.name}
                city={user?.city}
                deliveryAddress={user?.address}
                onEditAddress={() => {
                  setMobileDockOpen(false);
                  setProfileModalOpen(true);
                }}
                perPersonSplit={groupSession?.per_person_split}
                isGroupActive={Boolean(groupSession?.is_active)}
                onChangeQuantity={(id, nextQty) => void handleQuantityChange(id, nextQty)}
                onPreviewOrder={() => {
                  setMobileDockOpen(false);
                  void sendMessage("Preview my order");
                }}
              />
            ) : (
              <div className="flex-1 min-h-0 overflow-y-auto p-4 pb-[max(1rem,env(safe-area-inset-bottom))] space-y-5">
                <LiveOrderTracker
                  orderId={activeOrderId}
                  onOrderStatusChange={refreshOrders}
                  onStatusTransition={handleStatusTransition}
                />
                <PastOrdersCard
                  orders={orders}
                  disabled={sending}
                  onReorder={(prompt) => {
                    setMobileDockOpen(false);
                    void sendMessage(prompt);
                  }}
                  onSelectTrack={(id) => setActiveOrderId(id)}
                />
              </div>
            )}
          </div>
        </div>
      )}

      {/* Mobile Navigation & Profile Actions Sheet */}
      {mobileMenuOpen && (
        <div
          className="lg:hidden fixed inset-0 z-40 bg-[#1C1917]/35 backdrop-blur-[2px] flex items-end"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileMenuOpen(false);
          }}
        >
          <div className="w-full bg-white rounded-t-3xl border-t border-[#E6E1D6] p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] space-y-3 shadow-2xl">
            <div className="flex items-center justify-between pb-2 border-b border-[#F2EFE9]">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-[#1C1917] truncate">
                  {user?.name || "Account"}
                </p>
                <p className="text-xs text-[#57534E] truncate">{user?.email}</p>
              </div>
              <button
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                className="w-10 h-10 flex items-center justify-center rounded-full text-[#57534E] hover:bg-[#F2EFE9] cursor-pointer"
                aria-label="Close menu"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {user && (
              <button
                type="button"
                onClick={() => {
                  setMobileMenuOpen(false);
                  setProfileModalOpen(true);
                }}
                className="w-full min-h-[46px] flex items-center justify-between rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-4 py-2.5 text-left text-xs font-medium text-[#1C1917] cursor-pointer"
              >
                <span className="truncate pr-2">
                  {user.city} · {capitalize(user.diet)} · {allergenSummary} · ₹{user.default_budget}
                </span>
                <Pencil className="w-3.5 h-3.5 text-[#D94E2A] shrink-0" />
              </button>
            )}

            {weatherCtx && shortWeatherLabel && (
              <button
                type="button"
                disabled={sending}
                onClick={() => {
                  setMobileMenuOpen(false);
                  void sendMessage(weatherCtx.suggestion_prompt);
                }}
                className="w-full min-h-[44px] flex items-center justify-between rounded-xl border border-[#E6E1D6] px-4 py-2.5 text-xs font-medium text-[#57534E] cursor-pointer"
              >
                <span>{shortWeatherLabel}</span>
                <span className="text-[#D94E2A]">Suggest</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => {
                setMobileMenuOpen(false);
                void handleOpenGroupOrder();
              }}
              className="w-full min-h-[44px] flex items-center gap-2.5 rounded-xl border border-[#E6E1D6] px-4 py-2.5 text-sm font-medium text-[#1C1917] cursor-pointer"
            >
              <Users className="w-4 h-4 text-[#D94E2A]" />
              <span>
                Group Order
                {groupSession?.is_active && groupSession.participants.length > 0
                  ? ` (${groupSession.participants.length} joined)`
                  : ""}
              </span>
            </button>

            <button
              type="button"
              onClick={() => {
                setMobileMenuOpen(false);
                handleCopyToken();
              }}
              className="w-full min-h-[44px] flex items-center gap-2.5 rounded-xl border border-[#E6E1D6] px-4 py-2.5 text-sm font-medium text-[#1C1917] cursor-pointer"
            >
              <Copy className="w-4 h-4 text-[#57534E]" />
              <span>Copy MCP Token</span>
            </button>

            {ttsSupported && (
              <button
                type="button"
                onClick={() => {
                  const next = !ttsEnabled;
                  setTtsEnabled(next);
                  if (!next) stopSpeaking();
                }}
                className="w-full min-h-[44px] flex items-center justify-between rounded-xl border border-[#E6E1D6] px-4 py-2.5 text-sm font-medium text-[#1C1917] cursor-pointer"
              >
                <span className="inline-flex items-center gap-2.5">
                  {ttsEnabled ? (
                    <Volume2 className="w-4 h-4 text-[#1F7A4C]" />
                  ) : (
                    <VolumeX className="w-4 h-4 text-[#57534E]" />
                  )}
                  Read replies aloud
                </span>
                <span className="text-xs text-[#57534E]">{ttsEnabled ? "On" : "Off"}</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => {
                setMobileMenuOpen(false);
                handleLogout();
              }}
              className="w-full min-h-[44px] flex items-center gap-2.5 rounded-xl border border-[#C83232]/25 bg-[#FEF2F2] px-4 py-2.5 text-sm font-medium text-[#C83232] cursor-pointer"
            >
              <LogOut className="w-4 h-4" />
              <span>Log out</span>
            </button>
          </div>
        </div>
      )}

      {profileModalOpen && user && (
        <ProfileModal
          user={user}
          onClose={() => setProfileModalOpen(false)}
          onUpdated={setUser}
        />
      )}

      {groupModalOpen && (
        <GroupOrderModal
          session={groupSession}
          loading={groupLoading}
          closing={groupClosing}
          onClose={() => setGroupModalOpen(false)}
          onEndSession={() => void handleEndGroupSession()}
        />
      )}
    </div>
  );
}
