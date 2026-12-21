import { FormEvent, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, clearToken } from "../api/client";
import type { CartOut, ChatMessage, UserContext } from "../types/api";

export default function AppPage() {
  const navigate = useNavigate();
  const [user, setUser] = useState<UserContext | null>(null);
  const [cart, setCart] = useState<CartOut | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function loadInitial() {
      try {
        const [me, initialCart] = await Promise.all([api.me(), api.getCart()]);
        if (cancelled) return;
        setUser(me);
        setCart(initialCart);
      } catch {
        clearToken();
        navigate("/login", { replace: true });
      }
    }
    loadInitial();
    return () => {
      cancelled = true;
    };
  }, [navigate]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  function handleLogout() {
    clearToken();
    navigate("/login", { replace: true });
  }

  async function handleSend(e: FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || sending) return;

    setError(null);
    setInput("");
    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: trimmed,
    };
    setMessages((prev) => [...prev, userMsg]);
    setSending(true);

    try {
      const res = await api.chat(trimmed, conversationId);
      setConversationId(res.conversation_id);
      setCart(res.cart);
      const assistantMsg: ChatMessage = {
        id: `a-${Date.now()}`,
        role: "assistant",
        content: res.reply,
        tool_calls: res.tool_calls,
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach Genie");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-stone-50">
      <header className="bg-white border-b border-stone-200 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <span className="font-bold text-orange-600 text-lg">Twiggy Genie</span>
          {user && (
            <div className="flex items-center gap-2 text-xs text-stone-600">
              <span className="px-2 py-0.5 rounded-full bg-stone-100">{user.city}</span>
              <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 capitalize">
                {user.diet}
              </span>
              {user.allergens.length > 0 && (
                <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-700">
                  No: {user.allergens.join(", ")}
                </span>
              )}
            </div>
          )}
        </div>
        <div className="flex items-center gap-3">
          {user && <span className="text-sm text-stone-600">{user.name}</span>}
          <button
            type="button"
            onClick={handleLogout}
            className="text-xs font-medium text-stone-600 hover:text-stone-900 border border-stone-300 rounded-md px-3 py-1.5 cursor-pointer"
          >
            Logout
          </button>
        </div>
      </header>

      <main className="flex-1 max-w-6xl w-full mx-auto p-4 grid grid-cols-1 lg:grid-cols-3 gap-4 min-h-0">
        {/* Left: Chat */}
        <section className="lg:col-span-2 flex flex-col bg-white border border-stone-200 rounded-2xl overflow-hidden h-[calc(100vh-6rem)]">
          <div className="px-4 py-3 border-b border-stone-100 flex items-center justify-between">
            <h1 className="text-sm font-semibold text-stone-800">Genie Chat</h1>
            <span className="text-[11px] text-stone-400">
              v0.1 · Search, Menu, Cart via MCP
            </span>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {messages.length === 0 && (
              <div className="text-center text-sm text-stone-400 py-16">
                Ask Genie for restaurants, menus, or dishes to add to your cart.
                <div className="mt-2 text-xs text-stone-400">
                  e.g. &ldquo;Find spicy South Indian food under ₹350&rdquo;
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
                    <div className="flex flex-wrap gap-1.5 mb-1.5">
                      {msg.tool_calls.map((tc, idx) => (
                        <span
                          key={`${msg.id}-tc-${idx}`}
                          title={JSON.stringify(tc.args)}
                          className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full border ${
                            tc.status === "ok"
                              ? "bg-sky-50 text-sky-700 border-sky-200"
                              : "bg-red-50 text-red-700 border-red-200"
                          }`}
                        >
                          <span className="font-mono">{tc.name}</span>
                          <span className="opacity-70">{tc.latency_ms}ms</span>
                        </span>
                      ))}
                    </div>
                  )}

                <div
                  className={`max-w-[85%] rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap leading-relaxed ${
                    msg.role === "user"
                      ? "bg-orange-600 text-white rounded-br-sm"
                      : "bg-stone-100 text-stone-800 rounded-bl-sm"
                  }`}
                >
                  {msg.content}
                </div>
              </div>
            ))}

            {sending && (
              <div className="flex items-start">
                <div className="bg-stone-100 text-stone-500 text-sm px-4 py-2.5 rounded-2xl rounded-bl-sm">
                  Thinking via Bedrock &amp; MCP...
                </div>
              </div>
            )}
            <div ref={endRef} />
          </div>

          {error && (
            <div className="mx-4 mb-2 rounded-lg bg-red-50 border border-red-200 px-3 py-2 text-xs text-red-700">
              {error}
            </div>
          )}

          <form
            onSubmit={handleSend}
            className="p-3 border-t border-stone-100 flex items-center gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Genie what you're craving..."
              disabled={sending}
              className="flex-1 rounded-xl border border-stone-300 px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500 disabled:bg-stone-50"
            />
            <button
              type="submit"
              disabled={sending || !input.trim()}
              className="bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white text-sm font-medium px-4 py-2.5 rounded-xl transition cursor-pointer"
            >
              Send
            </button>
          </form>
        </section>

        {/* Right: Live Cart */}
        <aside className="bg-white border border-stone-200 rounded-2xl p-4 flex flex-col h-[calc(100vh-6rem)]">
          <div className="flex items-center justify-between pb-3 border-b border-stone-100">
            <h2 className="text-sm font-semibold text-stone-800">Live Cart</h2>
            {cart?.eta_mins != null && (
              <span className="text-xs text-stone-500">ETA ~{cart.eta_mins} min</span>
            )}
          </div>

          {!cart || cart.is_empty ? (
            <div className="flex-1 flex items-center justify-center text-sm text-stone-400 text-center px-4">
              Your cart is empty. Ask Genie to add a dish!
            </div>
          ) : (
            <>
              <div className="py-2.5 text-xs text-stone-500 border-b border-stone-100">
                From{" "}
                <span className="font-semibold text-stone-800">
                  {cart.restaurant_name || cart.restaurant_id}
                </span>
              </div>

              <ul className="flex-1 overflow-y-auto divide-y divide-stone-100">
                {cart.items.map((item) => (
                  <li key={item.item_id} className="py-3 flex items-start justify-between gap-2">
                    <div>
                      <div className="text-sm font-medium text-stone-800">
                        {item.dish_name}
                      </div>
                      <div className="text-[11px] text-stone-500 mt-0.5">
                        {item.dish_id} · ₹{item.unit_price_inr} × {item.quantity}
                      </div>
                    </div>
                    <div className="text-sm font-semibold text-stone-800">
                      ₹{item.line_total_inr}
                    </div>
                  </li>
                ))}
              </ul>

              <div className="pt-3 border-t border-stone-200 space-y-1.5 text-sm">
                <div className="flex justify-between text-stone-600">
                  <span>Subtotal</span>
                  <span>₹{cart.subtotal_inr}</span>
                </div>
                <div className="flex justify-between text-stone-600">
                  <span>Delivery fee</span>
                  <span>₹{cart.delivery_fee_inr}</span>
                </div>
                <div className="flex justify-between font-bold text-stone-900 text-base pt-1">
                  <span>Total</span>
                  <span>₹{cart.total_inr}</span>
                </div>
                {cart.over_budget && (
                  <div className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-md px-2.5 py-1.5 mt-2">
                    Over your ₹{cart.user_budget_inr} default budget.
                  </div>
                )}
              </div>
            </>
          )}
        </aside>
      </main>
    </div>
  );
}
