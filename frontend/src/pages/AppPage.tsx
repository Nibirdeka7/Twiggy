import { Check, Copy, LogOut, Send, Sparkles } from "lucide-react";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { useNavigate } from "react-router-dom";
import { api, clearToken, getToken } from "../api/client";
import CartPanel from "../components/cart/CartPanel";
import OrderPreviewCard from "../components/chat/OrderPreviewCard";
import ToolTraceCard from "../components/chat/ToolTraceCard";
import LiveOrderTracker from "../components/sidebar/LiveOrderTracker";
import PastOrdersCard from "../components/sidebar/PastOrdersCard";
import ProfileCard from "../components/sidebar/ProfileCard";
import type {
  CartOut,
  ChatMessage,
  OrderOut,
  OrderPreviewOut,
  ToolCallTrace,
  UsageMeta,
  UserContext,
} from "../types/api";

const STARTER_CHIPS = [
  "Kuch chatpata aur spicy veg khana hai under ₹350",
  "Fastest South Indian meal near me",
  "High-rated snacks under ₹300",
  "My usual order please",
];

function stripThinkingTags(text: string): string {
  return text
    .replace(/<thinking>[\s\S]*?<\/thinking>/gi, "")
    .replace(/<thinking>[\s\S]*$/gi, "")
    .trimStart();
}

export default function AppPage() {
  const navigate = useNavigate();
  const [user, setUser] = useState<UserContext | null>(null);
  const [cart, setCart] = useState<CartOut | null>(null);
  const [orders, setOrders] = useState<OrderOut[]>([]);
  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [updatingItemId, setUpdatingItemId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);

  const endRef = useRef<HTMLDivElement | null>(null);
  const streamAbortRef = useRef<AbortController | null>(null);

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
      // ignore transient refresh failure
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
    };
  }, [navigate]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  function handleLogout() {
    streamAbortRef.current?.abort();
    clearToken();
    navigate("/login", { replace: true });
  }

  async function handleCopyToken() {
    const token = getToken();
    if (!token) return;
    try {
      await navigator.clipboard.writeText(token);
      setCopiedToken(true);
      setTimeout(() => setCopiedToken(false), 1800);
    } catch {
      setError("Could not copy MCP token to clipboard.");
    }
  }

  async function handleQuantityChange(itemId: string, nextQty: number) {
    setUpdatingItemId(itemId);
    setError(null);
    try {
      const updated = await api.patchCartItem(itemId, nextQty);
      setCart(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update cart item.");
    } finally {
      setUpdatingItemId(null);
    }
  }

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending) return;

    streamAbortRef.current?.abort();
    const controller = new AbortController();
    streamAbortRef.current = controller;

    setError(null);
    setInput("");
    setSending(true);

    const userMsgId = `u-${Date.now()}`;
    const assistantMsgId = `a-${Date.now() + 1}`;
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: trimmed },
      {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        tool_calls: [],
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
          } else if (evt.event === "token" && typeof data.delta === "string") {
            const delta = data.delta;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: m.content + delta } : m,
              ),
            );
          } else if (evt.event === "tool_end") {
            const trace: ToolCallTrace = {
              name: String(data.tool || "tool"),
              args: (data.args as Record<string, unknown>) || {},
              status: String(data.status || "ok"),
              latency_ms: Number(data.latency_ms || 0),
              injections_sanitized: Number(data.injections_sanitized || 0),
              error: typeof data.error === "string" ? data.error : null,
            };
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? { ...m, tool_calls: [...(m.tool_calls || []), trace] }
                  : m,
              ),
            );
          } else if (evt.event === "cart_updated" && data.cart) {
            setCart(data.cart as CartOut);
          } else if (evt.event === "preview_ready") {
            const preview = evt.data as OrderPreviewOut;
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantMsgId ? { ...m, preview } : m)),
            );
          } else if (evt.event === "order_placed" && typeof data.order_id === "string") {
            setActiveOrderId(data.order_id);
            void refreshOrders();
          } else if (evt.event === "done") {
            const usage = (data.usage as UsageMeta) || null;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, isStreaming: false, usage } : m,
              ),
            );
          } else if (evt.event === "error") {
            setError(String(data.message || "Genie encountered an error."));
          }
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        setError(err instanceof Error ? err.message : "Failed to reach Genie");
      }
    } finally {
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantMsgId ? { ...m, isStreaming: false } : m)),
      );
      setSending(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void sendMessage(input);
  }

  return (
    <div className="min-h-screen flex flex-col bg-gray-50 text-gray-900">
      {/* Top Bar */}
      <header className="bg-white border-b border-gray-200 px-5 py-2.5 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-lg bg-orange-600 text-white flex items-center justify-center font-bold text-sm">
            T
          </div>
          <span className="font-bold text-gray-900 tracking-tight">Twiggy Genie</span>
          <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-orange-50 text-orange-700 border border-orange-200">
            MCP + Bedrock
          </span>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={handleCopyToken}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-gray-600 hover:text-gray-900 border border-gray-200 bg-white hover:bg-gray-50 rounded-lg px-2.5 py-1.5 transition cursor-pointer"
            title="Copy Bearer token for Cursor / MCP Inspector"
          >
            {copiedToken ? (
              <>
                <Check className="w-3.5 h-3.5 text-emerald-600" />
                Copied!
              </>
            ) : (
              <>
                <Copy className="w-3.5 h-3.5" />
                Copy MCP Token
              </>
            )}
          </button>

          {user && (
            <span className="hidden sm:inline text-xs font-medium text-gray-600 px-1">
              {user.name}
            </span>
          )}

          <button
            type="button"
            onClick={handleLogout}
            className="inline-flex items-center gap-1 text-xs font-medium text-gray-500 hover:text-gray-900 border border-gray-200 rounded-lg px-2.5 py-1.5 transition cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            Logout
          </button>
        </div>
      </header>

      {/* 3-Column Desktop Shell: 22% | 50% | 28% */}
      <main className="flex-1 w-full px-4 py-3 grid grid-cols-1 lg:grid-cols-[22%_50%_28%] gap-3 min-h-0 h-[calc(100vh-3.5rem)]">
        {/* Left Sidebar (22%) */}
        <section className="flex flex-col gap-3 overflow-y-auto pr-0.5 min-h-0">
          {user && <ProfileCard user={user} onUpdated={setUser} />}
          <PastOrdersCard
            orders={orders}
            disabled={sending}
            onReorder={(prompt) => void sendMessage(prompt)}
            onSelectTrack={(id) => setActiveOrderId(id)}
          />
          <LiveOrderTracker orderId={activeOrderId} onOrderStatusChange={refreshOrders} />
        </section>

        {/* Center Chat Panel (50%) */}
        <section className="flex flex-col bg-white border border-gray-200 rounded-xl overflow-hidden min-h-0 h-full">
          <div className="px-4 py-2.5 border-b border-gray-100 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-orange-600" />
              <h1 className="text-sm font-semibold text-gray-900">Genie Assistant</h1>
            </div>
            <span className="text-[11px] text-gray-400">Live SSE · 8 MCP tools</span>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {messages.length === 0 && (
              <div className="py-12 text-center space-y-4">
                <div>
                  <p className="text-sm font-medium text-gray-700">
                    What are you craving today{user ? `, ${user.name.split(" ")[0]}` : ""}?
                  </p>
                  <p className="text-xs text-gray-400 mt-1">
                    All suggestions automatically honor your diet &amp; allergen guardrails.
                  </p>
                </div>
                <div className="flex flex-wrap justify-center gap-2 max-w-lg mx-auto">
                  {STARTER_CHIPS.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      onClick={() => void sendMessage(chip)}
                      className="text-xs px-3 py-1.5 rounded-full border border-gray-200 bg-gray-50 hover:bg-orange-50 hover:border-orange-200 hover:text-orange-700 text-gray-700 transition cursor-pointer"
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${
                  msg.role === "user" ? "items-end" : "items-start"
                }`}
              >
                {msg.role === "assistant" &&
                  msg.tool_calls &&
                  msg.tool_calls.length > 0 && (
                    <div className="w-full max-w-[90%] space-y-1.5 mb-2">
                      {msg.tool_calls.map((tc, idx) => (
                        <ToolTraceCard key={`${msg.id}-tc-${idx}`} trace={tc} />
                      ))}
                    </div>
                  )}

                {(msg.content || msg.isStreaming) && (
                  <div
                    className={`max-w-[90%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
                      msg.role === "user"
                        ? "bg-orange-600 text-white rounded-br-sm whitespace-pre-wrap"
                        : "bg-gray-100 text-gray-900 rounded-bl-sm"
                    }`}
                  >
                    {msg.role === "assistant" ? (
                      msg.content ? (
                        <ReactMarkdown
                          components={{
                            p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
                            ul: ({ children }) => (
                              <ul className="list-disc pl-5 mb-2 last:mb-0 space-y-1">
                                {children}
                              </ul>
                            ),
                            ol: ({ children }) => (
                              <ol className="list-decimal pl-5 mb-2 last:mb-0 space-y-1">
                                {children}
                              </ol>
                            ),
                            li: ({ children }) => <li className="leading-snug">{children}</li>,
                            strong: ({ children }) => (
                              <strong className="font-semibold text-gray-950">{children}</strong>
                            ),
                            h1: ({ children }) => (
                              <h1 className="text-base font-bold mb-1.5">{children}</h1>
                            ),
                            h2: ({ children }) => (
                              <h2 className="text-sm font-bold mb-1">{children}</h2>
                            ),
                            h3: ({ children }) => (
                              <h3 className="text-sm font-semibold mb-1">{children}</h3>
                            ),
                            code: ({ children }) => (
                              <code className="font-mono text-xs bg-gray-200/80 text-gray-900 px-1 py-0.5 rounded">
                                {children}
                              </code>
                            ),
                            a: ({ href, children }) => (
                              <a
                                href={href}
                                target="_blank"
                                rel="noreferrer"
                                className="text-orange-700 underline hover:text-orange-800"
                              >
                                {children}
                              </a>
                            ),
                          }}
                        >
                          {stripThinkingTags(msg.content)}
                        </ReactMarkdown>
                      ) : (
                        <span className="text-gray-400 text-xs">Thinking via Bedrock &amp; MCP...</span>
                      )
                    ) : (
                      msg.content
                    )}
                  </div>
                )}

                {msg.role === "assistant" && msg.preview && (
                  <OrderPreviewCard
                    preview={msg.preview}
                    disabled={sending}
                    onConfirm={() => void sendMessage("Yes, confirm")}
                  />
                )}

                {msg.role === "assistant" &&
                  !msg.isStreaming &&
                  msg.usage &&
                  ((msg.usage.input_tokens || 0) > 0 || (msg.usage.output_tokens || 0) > 0) && (
                    <span className="text-[10px] text-gray-400 mt-1 px-1">
                      {msg.usage.input_tokens ?? 0} in / {msg.usage.output_tokens ?? 0} out tokens
                      {typeof msg.usage.est_cost_usd === "number"
                        ? ` · $${msg.usage.est_cost_usd.toFixed(5)}`
                        : ""}
                    </span>
                  )}
              </div>
            ))}
            <div ref={endRef} />
          </div>

          {error && (
            <div className="mx-4 mb-2 rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
              {error}
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            className="p-3 border-t border-gray-100 flex items-center gap-2 bg-white"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Genie for dishes, tweaks, or 'preview order'..."
              disabled={sending}
              className="flex-1 rounded-xl border border-gray-300 px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500 disabled:bg-gray-50"
            />
            <button
              type="submit"
              disabled={sending || !input.trim()}
              className="inline-flex items-center gap-1.5 bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2.5 rounded-xl transition cursor-pointer"
            >
              <Send className="w-3.5 h-3.5" />
              Send
            </button>
          </form>
        </section>

        {/* Right Panel (28%): Live Cart */}
        <div className="min-h-0 h-full overflow-hidden">
          <CartPanel
            cart={cart}
            updatingItemId={updatingItemId}
            chatBusy={sending}
            onChangeQuantity={(id, nextQty) => void handleQuantityChange(id, nextQty)}
            onPreviewOrder={() => void sendMessage("Preview my order")}
          />
        </div>
      </main>
    </div>
  );
}
