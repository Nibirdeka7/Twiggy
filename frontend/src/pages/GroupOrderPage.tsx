import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Clock,
  EyeOff,
  Flame,
  Lock,
  Minus,
  PackageCheck,
  Plus,
  Shield,
  ShoppingBag,
  Star,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import DietDot from "../components/common/DietDot";
import type {
  DietType,
  GroupDishOut,
  GroupMenuOut,
  GroupSessionPublicOut,
} from "../types/api";

const ALLERGEN_OPTIONS = ["peanut", "tree_nut", "gluten", "soy", "dairy", "egg", "shellfish"];
const DIET_OPTIONS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Egg" },
  { value: "nonveg", label: "Non-Veg" },
];
const STAGES = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;
const STAGE_LABELS: Record<string, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
};

interface SavedGuestProfile {
  display_name: string;
  diet: DietType;
  allergens: string[];
}

function loadSavedGuest(storageKey: string): SavedGuestProfile | null {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SavedGuestProfile>;
    if (!parsed.display_name || typeof parsed.display_name !== "string") return null;
    return {
      display_name: parsed.display_name,
      diet: (parsed.diet as DietType) || "veg",
      allergens: Array.isArray(parsed.allergens) ? parsed.allergens : [],
    };
  } catch {
    return null;
  }
}

export default function GroupOrderPage() {
  const { code = "" } = useParams();
  const storageKey = `twiggy_group_${code.toUpperCase()}`;

  const [session, setSession] = useState<GroupSessionPublicOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [fatalError, setFatalError] = useState<string | null>(null);

  const [guest, setGuest] = useState<SavedGuestProfile | null>(() => loadSavedGuest(storageKey));
  const [displayName, setDisplayName] = useState(() => guest?.display_name ?? "");
  const [diet, setDiet] = useState<DietType>(() => guest?.diet ?? "veg");
  const [allergens, setAllergens] = useState<string[]>(() => guest?.allergens ?? []);
  const [joining, setJoining] = useState(false);

  const [selectedMenu, setSelectedMenu] = useState<GroupMenuOut | null>(null);
  const [loadingMenu, setLoadingMenu] = useState(false);
  const [showBlocked, setShowBlocked] = useState(false);
  const [busyDishId, setBusyDishId] = useState<string | null>(null);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);
  const [notice, setNotice] = useState<{ kind: "error" | "ok"; text: string } | null>(null);

  const showNotice = useCallback((kind: "error" | "ok", text: string) => {
    setNotice({ kind, text });
    window.setTimeout(() => {
      setNotice((prev) => (prev?.text === text ? null : prev));
    }, 4500);
  }, []);

  const refreshSession = useCallback(async () => {
    if (!code) return;
    try {
      const data = await api.getGroupSession(code);
      setSession(data);
      setFatalError(null);
    } catch (err) {
      setFatalError(err instanceof Error ? err.message : "Group session unavailable.");
    } finally {
      setLoading(false);
    }
  }, [code]);

  const placedStatus = session?.placed_order?.status;
  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    if (placedStatus === "DELIVERED" || placedStatus === "CANCELLED") {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshSession();
    }, 4000);
    return () => window.clearInterval(timer);
  }, [refreshSession, placedStatus]);

  const loadMenu = useCallback(
    async (restaurantId: string, participantName?: string) => {
      setLoadingMenu(true);
      try {
        const menu = await api.getGroupMenu(code, restaurantId, participantName, true);
        setSelectedMenu(menu);
      } catch (err) {
        showNotice("error", err instanceof Error ? err.message : "Could not load menu.");
      } finally {
        setLoadingMenu(false);
      }
    },
    [code, showNotice],
  );

  useEffect(() => {
    if (
      guest &&
      session &&
      !session.placed_order &&
      session.current_restaurant_id &&
      selectedMenu?.restaurant_id !== session.current_restaurant_id
    ) {
      void loadMenu(session.current_restaurant_id, guest.display_name);
    }
  }, [
    guest,
    session?.current_restaurant_id,
    session?.placed_order,
    selectedMenu?.restaurant_id,
    loadMenu,
  ]);

  function toggleAllergen(alg: string) {
    setAllergens((prev) =>
      prev.includes(alg) ? prev.filter((item) => item !== alg) : [...prev, alg],
    );
  }

  async function handleJoin(e: FormEvent) {
    e.preventDefault();
    const trimmed = displayName.trim();
    if (!trimmed || joining) return;
    setJoining(true);
    try {
      const updated = await api.joinGroupSession(code, {
        display_name: trimmed,
        diet,
        allergens,
      });
      const profile: SavedGuestProfile = { display_name: trimmed, diet, allergens };
      localStorage.setItem(storageKey, JSON.stringify(profile));
      setGuest(profile);
      setSession(updated);
      setSelectedMenu(null);
      showNotice("ok", `Joined as ${trimmed}. Table allergen shields updated.`);
    } catch (err) {
      showNotice("error", err instanceof Error ? err.message : "Could not join group order.");
    } finally {
      setJoining(false);
    }
  }

  function handleSwitchMember() {
    localStorage.removeItem(storageKey);
    setGuest(null);
    setSelectedMenu(null);
    setDisplayName("");
    setDiet("veg");
    setAllergens([]);
  }

  async function handleAddDish(dish: GroupDishOut) {
    if (!guest || busyDishId) return;
    setBusyDishId(dish.id);
    try {
      const updated = await api.addGroupItem(code, {
        participant_name: guest.display_name,
        restaurant_id: dish.restaurant_id,
        dish_id: dish.id,
        quantity: 1,
      });
      setSession(updated);
      showNotice("ok", `Added ${dish.name} to shared cart.`);
    } catch (err) {
      showNotice("error", err instanceof Error ? err.message : "Blocked by group guardrail.");
    } finally {
      setBusyDishId(null);
    }
  }

  async function handlePatchItem(itemId: string, nextQty: number) {
    if (!guest || busyItemId) return;
    setBusyItemId(itemId);
    try {
      const updated = await api.patchGroupItem(code, itemId, {
        participant_name: guest.display_name,
        quantity: nextQty,
      });
      setSession(updated);
    } catch (err) {
      showNotice("error", err instanceof Error ? err.message : "Could not update item.");
    } finally {
      setBusyItemId(null);
    }
  }

  function findMyCartItem(dishId: string) {
    if (!guest || !session) return undefined;
    const me = guest.display_name.trim().toLowerCase();
    return session.cart.items.find(
      (i) => i.dish_id === dishId && (i.added_by_name || "").trim().toLowerCase() === me,
    );
  }

  if (loading) {
    return (
      <div className="h-[100dvh] w-full bg-[#FAF8F4] flex items-center justify-center text-sm text-[#57534E]">
        Loading group order...
      </div>
    );
  }

  if (fatalError || !session) {
    return (
      <div className="h-[100dvh] w-full bg-[#FAF8F4] flex items-center justify-center p-5">
        <div className="max-w-md w-full bg-white rounded-3xl border border-[#E6E1D6] p-7 sm:p-8 text-center space-y-3 shadow-[0_12px_40px_rgba(28,25,23,0.06)]">
          <AlertTriangle className="w-8 h-8 text-[#C83232] mx-auto" />
          <h1 className="font-display text-xl font-semibold text-[#1C1917]">
            Group Session Unavailable
          </h1>
          <p className="text-xs text-[#57534E] leading-relaxed break-words">
            {fatalError || "This group link is invalid or has expired."}
          </p>
        </div>
      </div>
    );
  }

  const placed = session.placed_order;
  const sharedCartCount = session.cart.items.reduce((sum, i) => sum + i.quantity, 0);

  return (
    <div className="h-[100dvh] w-full overflow-hidden flex flex-col bg-[#FAF8F4] text-[#1C1917]">
      {/* Top Bar */}
      <header className="min-h-14 shrink-0 bg-[#FAF8F4]/90 backdrop-blur-md border-b border-[#E6E1D6] px-3 sm:px-6 py-2 flex items-center justify-between gap-2 sm:gap-4">
        <div className="flex items-center gap-2 min-w-0">
          <div className="w-7 h-7 rounded-full bg-[#FDF0EC] border border-[#D94E2A]/20 text-[#D94E2A] flex items-center justify-center shrink-0">
            <Flame className="w-3.5 h-3.5" strokeWidth={2.2} />
          </div>
          <span className="font-display text-base sm:text-lg font-semibold text-[#1C1917] whitespace-nowrap">
            Twiggy Genie
          </span>
          <span className="hidden sm:inline text-[#D6CFC2]">·</span>
          <span className="text-[11px] sm:text-xs font-mono-tech font-medium text-[#57534E] bg-white border border-[#E6E1D6] px-2 py-0.5 rounded-full truncate">
            {session.code}
          </span>
          <span className="hidden md:inline-flex items-center text-xs text-[#57534E] ml-1">
            Host: <strong className="text-[#1C1917] ml-1 font-medium">{session.host_name}</strong>
            <span className="mx-1.5 text-[#A8A29E]">·</span>
            {session.city}
          </span>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {session.combined_allergens.map((alg) => (
            <span
              key={alg}
              className="hidden sm:inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-[#FEF2F2] text-[#C83232] border border-[#C83232]/20 capitalize"
            >
              <Shield className="w-3 h-3" />
              No {alg.replace("_", " ")}
            </span>
          ))}
          <span className="inline-flex items-center gap-1 text-[11px] sm:text-xs font-medium px-2.5 py-1 rounded-full bg-white border border-[#E6E1D6] text-[#1C1917] num-tabular">
            <Users className="w-3.5 h-3.5 text-[#D94E2A]" />
            {session.participants.length}
          </span>
          {!placed && (
            <button
              type="button"
              onClick={() => setMobileCartOpen(true)}
              className="lg:hidden inline-flex items-center gap-1.5 min-h-[38px] text-xs font-semibold px-3 py-1 rounded-full bg-[#D94E2A] text-white cursor-pointer num-tabular"
            >
              <ShoppingBag className="w-3.5 h-3.5" />
              {sharedCartCount > 0 ? `${sharedCartCount} · ₹${session.cart.total_inr}` : "Cart"}
            </button>
          )}
        </div>
      </header>

      {/* Toast */}
      {notice && (
        <div
          className={`fixed top-16 left-1/2 -translate-x-1/2 z-50 rounded-full border px-4 py-2 text-xs font-medium shadow-[0_8px_24px_rgba(28,25,23,0.12)] max-w-md ${
            notice.kind === "error"
              ? "bg-[#FEF2F2] border-[#C83232]/25 text-[#C83232]"
              : "bg-[#1C1917] border-[#1C1917] text-[#FAF8F4]"
          }`}
        >
          {notice.text}
        </div>
      )}

      {/* LIVE TRACKING STATE */}
      {placed ? (
        <main className="flex-1 min-h-0 overflow-y-auto p-6">
          <div className="max-w-4xl mx-auto grid grid-cols-1 md:grid-cols-12 gap-6">
            <section className="md:col-span-7 bg-white rounded-3xl border border-[#E6E1D6] shadow-[0_2px_12px_rgba(28,25,23,0.04)] p-7 space-y-6">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1F7A4C] bg-[#ECF7F0] px-3 py-1 rounded-full mb-3">
                    <Check className="w-3.5 h-3.5" strokeWidth={2.5} />
                    Order Placed by {session.host_name}!
                  </span>
                  <h1 className="font-display text-2xl font-semibold text-[#1C1917]">
                    {placed.restaurant_name}
                  </h1>
                  <p className="text-xs text-[#A8A29E] font-mono-tech mt-1">
                    Order #{placed.order_id.slice(0, 8)}
                  </p>
                </div>
                {placed.status !== "DELIVERED" && placed.status !== "CANCELLED" && (
                  <span className="inline-flex items-center gap-1 text-xs font-medium text-[#1F7A4C] bg-[#ECF7F0] px-3 py-1 rounded-full shrink-0 num-tabular">
                    <Clock className="w-3.5 h-3.5" />~{placed.remaining_eta_mins} min left
                  </span>
                )}
              </div>

              {placed.status === "CANCELLED" ? (
                <div className="flex items-center gap-2 rounded-2xl bg-[#FEF2F2] border border-[#C83232]/25 px-4 py-3 text-sm text-[#C83232]">
                  <XCircle className="w-5 h-5 shrink-0" />
                  <span>This group order was cancelled.</span>
                </div>
              ) : (
                <ol className="space-y-3 pt-1">
                  {STAGES.map((st, idx) => {
                    const currentIdx = STAGES.indexOf(placed.status as (typeof STAGES)[number]);
                    const reached = currentIdx >= idx;
                    const current = currentIdx === idx;
                    return (
                      <li key={st} className="flex items-center gap-3 text-sm">
                        {reached ? (
                          st === "DELIVERED" ? (
                            <span className="w-5 h-5 rounded-full bg-[#1F7A4C] text-white flex items-center justify-center shrink-0">
                              <PackageCheck className="w-3 h-3" />
                            </span>
                          ) : (
                            <span
                              className={`w-5 h-5 rounded-full bg-[#1F7A4C] text-white flex items-center justify-center shrink-0 ${
                                current ? "ring-4 ring-[#ECF7F0]" : ""
                              }`}
                            >
                              <Check className="w-3 h-3" strokeWidth={2.5} />
                            </span>
                          )
                        ) : (
                          <span className="w-5 h-5 rounded-full border border-[#D6CFC2] bg-white shrink-0" />
                        )}
                        <span
                          className={
                            current
                              ? "font-semibold text-[#1C1917]"
                              : reached
                                ? "text-[#57534E]"
                                : "text-[#A8A29E]"
                          }
                        >
                          {STAGE_LABELS[st]}
                        </span>
                      </li>
                    );
                  })}
                </ol>
              )}

              <div className="pt-4 border-t border-dashed border-[#E6E1D6]">
                <h2 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#A8A29E] mb-3">
                  Ordered Items
                </h2>
                <ul className="space-y-2.5 text-[13px]">
                  {placed.items.map((item) => (
                    <li
                      key={`${item.dish_id}-${item.added_by_name ?? "host"}`}
                      className="flex items-center justify-between gap-2"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="text-[#1C1917] font-medium truncate">
                          <span className="text-[#57534E] num-tabular">{item.quantity}×</span>{" "}
                          {item.dish_name}
                        </span>
                        <span
                          className={`text-[10px] font-medium px-2 py-0.5 rounded-full shrink-0 ${
                            item.added_by_name
                              ? "bg-[#FDF0EC] text-[#D94E2A]"
                              : "bg-[#F2EFE9] text-[#57534E]"
                          }`}
                        >
                          {item.added_by_name ? `Added by ${item.added_by_name}` : "Host"}
                        </span>
                      </div>
                      <span className="font-semibold text-[#1C1917] num-tabular shrink-0">
                        ₹{item.line_total_inr}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            </section>

            <aside className="md:col-span-5 bg-white rounded-3xl border border-[#E6E1D6] shadow-[0_2px_12px_rgba(28,25,23,0.04)] p-7 space-y-5 h-fit">
              <h2 className="font-display text-lg font-semibold text-[#1C1917]">
                Final Per-Person Split
              </h2>
              <ul className="space-y-2.5">
                {placed.per_person_split.map((row) => (
                  <li
                    key={row.name}
                    className="rounded-2xl bg-[#FAF8F4] border border-[#E6E1D6] px-4 py-3 flex items-center justify-between text-xs"
                  >
                    <div>
                      <p className="font-semibold text-[#1C1917]">
                        {row.name}
                        {row.name === session.host_name ? " (Host)" : ""}
                      </p>
                      <p className="text-[11px] text-[#57534E] mt-0.5 num-tabular">
                        Items ₹{row.subtotal_inr} + Delivery ₹{row.delivery_share_inr}
                      </p>
                    </div>
                    <span className="text-sm font-semibold text-[#1C1917] num-tabular">
                      ₹{row.total_inr}
                    </span>
                  </li>
                ))}
              </ul>
              <div className="pt-3 border-t border-dashed border-[#E6E1D6] space-y-1.5 text-[13px]">
                <div className="flex justify-between text-[#57534E]">
                  <span>Subtotal</span>
                  <span className="num-tabular">₹{placed.subtotal_inr}</span>
                </div>
                <div className="flex justify-between text-[#57534E]">
                  <span>Delivery fee</span>
                  <span className="num-tabular">₹{placed.delivery_fee_inr}</span>
                </div>
                <div className="flex justify-between text-[15px] font-semibold text-[#1C1917] pt-1.5">
                  <span>Grand Total</span>
                  <span className="num-tabular">₹{placed.total_inr}</span>
                </div>
              </div>
            </aside>
          </div>
        </main>
      ) : (
        /* ORDERING STATE (2-Pane Warm Parchment + White Dock) */
        <main className="flex-1 min-h-0 flex overflow-hidden">
          {/* Left: Join Form or Safe Catalog */}
          <section className="flex-1 min-w-0 min-h-0 flex flex-col bg-[#FAF8F4]">
            {!guest ? (
              <div className="flex-1 min-h-0 overflow-y-auto p-6 flex items-center justify-center">
                <form
                  onSubmit={handleJoin}
                  className="max-w-md w-full bg-white border border-[#E6E1D6] rounded-3xl shadow-[0_12px_40px_rgba(28,25,23,0.06)] p-7 space-y-5"
                >
                  <div>
                    <h1 className="font-display text-2xl font-semibold text-[#1C1917]">
                      Join {session.host_name}&apos;s Table
                    </h1>
                    <p className="text-xs text-[#57534E] mt-1 leading-relaxed">
                      Enter your name and dietary rules. Everyone&apos;s allergens combine automatically to protect the whole group.
                    </p>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-[#57534E] mb-1">
                      Your Name
                    </label>
                    <input
                      type="text"
                      required
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="e.g. Nibir"
                      className="w-full min-h-[44px] rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3.5 py-2.5 text-base sm:text-sm text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
                    />
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-[#57534E] mb-1.5">Diet</label>
                    <div className="grid grid-cols-4 gap-1 bg-[#F2EFE9] p-1 rounded-xl">
                      {DIET_OPTIONS.map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setDiet(opt.value)}
                          className={`py-2 rounded-lg text-xs font-medium transition cursor-pointer ${
                            diet === opt.value
                              ? "bg-[#1F7A4C] text-white shadow-xs"
                              : "text-[#57534E] hover:text-[#1C1917]"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-[#57534E] mb-1.5">
                      Allergens (optional)
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {ALLERGEN_OPTIONS.map((alg) => {
                        const active = allergens.includes(alg);
                        return (
                          <button
                            key={alg}
                            type="button"
                            onClick={() => toggleAllergen(alg)}
                            className={`px-2.5 py-1 rounded-full text-xs font-medium border transition cursor-pointer capitalize ${
                              active
                                ? "bg-[#FEF2F2] text-[#C83232] border-[#C83232]/40"
                                : "bg-white text-[#57534E] border-[#E6E1D6] hover:border-[#C83232]/40"
                            }`}
                          >
                            {alg.replace("_", " ")}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={joining || !displayName.trim()}
                    className="w-full min-h-[44px] bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-50 text-white text-sm font-semibold py-2.5 rounded-xl cursor-pointer transition"
                  >
                    {joining ? "Joining..." : "Join & Browse Menu"}
                  </button>
                </form>
              </div>
            ) : selectedMenu ? (
              <>
                <div className="shrink-0 px-6 py-4 border-b border-[#E6E1D6] bg-[#FAF8F4] flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    {!session.current_restaurant_id && (
                      <button
                        type="button"
                        onClick={() => setSelectedMenu(null)}
                        className="inline-flex items-center gap-1 text-xs font-medium text-[#57534E] hover:text-[#1C1917] bg-white border border-[#E6E1D6] rounded-full px-3 py-1 cursor-pointer transition"
                      >
                        <ArrowLeft className="w-3.5 h-3.5" />
                        Back
                      </button>
                    )}
                    <div className="min-w-0">
                      <h2 className="font-display text-xl font-semibold text-[#1C1917] leading-tight truncate">
                        {selectedMenu.restaurant_name}
                      </h2>
                      <p className="text-xs text-[#57534E] mt-0.5 num-tabular">
                        {selectedMenu.cuisine} · {selectedMenu.safe_dishes.length} safe dishes
                        {selectedMenu.blocked_count > 0
                          ? ` · ${selectedMenu.blocked_count} blocked`
                          : ""}
                      </p>
                      {session.current_restaurant_name && (
                        <p className="inline-flex items-center gap-1 text-[11px] font-medium text-[#D94E2A] mt-1">
                          <Lock className="w-3 h-3" />
                          Group orders share one restaurant &amp; delivery fee — locked to{" "}
                          {session.current_restaurant_name}.
                        </p>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center gap-3">
                    {selectedMenu.blocked_count > 0 && (
                      <label className="inline-flex items-center gap-1.5 text-xs font-medium text-[#57534E] cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={showBlocked}
                          onChange={(e) => setShowBlocked(e.target.checked)}
                          className="accent-[#D94E2A]"
                        />
                        Show blocked items
                      </label>
                    )}
                    <button
                      type="button"
                      onClick={handleSwitchMember}
                      className="text-xs text-[#57534E] hover:text-[#1C1917] underline underline-offset-2 cursor-pointer"
                    >
                      Switch member ({guest.display_name})
                    </button>
                  </div>
                </div>

                <div className="flex-1 min-h-0 overflow-y-auto p-6">
                  <div className="max-w-4xl mx-auto grid grid-cols-1 md:grid-cols-2 gap-3.5">
                    {selectedMenu.safe_dishes.map((dish) => {
                      const mine = findMyCartItem(dish.id);
                      const isBusy =
                        busyDishId === dish.id || (mine && busyItemId === mine.item_id);
                      return (
                        <div
                          key={dish.id}
                          className="bg-white border border-[#E6E1D6] hover:border-[#D6CFC2] rounded-2xl p-4 flex items-start justify-between gap-3 transition"
                        >
                          <div className="space-y-1.5 min-w-0">
                            <div className="flex items-center gap-2">
                              <DietDot vegType={dish.veg_type} />
                              <p className="text-[13px] font-semibold text-[#1C1917] truncate">
                                {dish.name}
                              </p>
                            </div>
                            <p className="text-xs text-[#57534E] num-tabular">
                              <span className="font-semibold text-[#1C1917]">₹{dish.price}</span> ·{" "}
                              {dish.prep_minutes}m · ★ {dish.rating.toFixed(1)}
                            </p>
                            <div className="flex items-center gap-1.5 flex-wrap">
                              {dish.jain_friendly && (
                                <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#ECF7F0] text-[#1F7A4C]">
                                  Jain
                                </span>
                              )}
                              {dish.spice_level >= 3 && (
                                <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#FDF0EC] text-[#D94E2A]">
                                  Spice {dish.spice_level}/5
                                </span>
                              )}
                            </div>
                          </div>

                          {mine ? (
                            <div className="inline-flex items-center rounded-full border border-[#D94E2A]/30 bg-[#FDF0EC] shrink-0">
                              <button
                                type="button"
                                disabled={Boolean(isBusy)}
                                onClick={() =>
                                  void handlePatchItem(mine.item_id, Math.max(0, mine.quantity - 1))
                                }
                                className="p-1.5 text-[#D94E2A] hover:bg-[#D94E2A]/10 disabled:opacity-40 cursor-pointer rounded-l-full"
                                aria-label="Decrease quantity"
                              >
                                <Minus className="w-3 h-3" />
                              </button>
                              <span className="px-2 text-xs font-semibold text-[#1C1917] num-tabular">
                                {mine.quantity}
                              </span>
                              <button
                                type="button"
                                disabled={Boolean(isBusy)}
                                onClick={() => void handlePatchItem(mine.item_id, mine.quantity + 1)}
                                className="p-1.5 text-[#D94E2A] hover:bg-[#D94E2A]/10 disabled:opacity-40 cursor-pointer rounded-r-full"
                                aria-label="Increase quantity"
                              >
                                <Plus className="w-3 h-3" />
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              disabled={Boolean(isBusy)}
                              onClick={() => void handleAddDish(dish)}
                              className="inline-flex items-center gap-1 bg-white border border-[#E6E1D6] hover:border-[#D94E2A] hover:text-[#D94E2A] disabled:opacity-50 text-[#1C1917] text-xs font-semibold px-3 py-1.5 rounded-full shrink-0 cursor-pointer transition"
                            >
                              {busyDishId === dish.id ? (
                                <Check className="w-3.5 h-3.5 text-[#1F7A4C]" />
                              ) : (
                                <Plus className="w-3.5 h-3.5" />
                              )}
                              Add
                            </button>
                          )}
                        </div>
                      );
                    })}

                    {showBlocked &&
                      (selectedMenu.blocked_dishes || []).map((dish) => (
                        <div
                          key={`blk-${dish.id}`}
                          className="border border-[#E6E1D6] rounded-2xl p-4 bg-[#F2EFE9]/70 opacity-70 space-y-1.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2 min-w-0">
                              <DietDot vegType={dish.veg_type} />
                              <p className="text-[13px] font-medium text-[#57534E] truncate line-through">
                                {dish.name}
                              </p>
                            </div>
                            <EyeOff className="w-3.5 h-3.5 text-[#A8A29E] shrink-0" />
                          </div>
                          <p className="text-xs text-[#A8A29E] num-tabular">₹{dish.price}</p>
                          <span className="inline-block text-[10px] font-medium px-2.5 py-0.5 rounded-full bg-[#FEF2F2] text-[#C83232] border border-[#C83232]/20">
                            {dish.blocked_reason || "Blocked by group guardrails"}
                          </span>
                        </div>
                      ))}
                  </div>
                </div>
              </>
            ) : (
              <>
                <div className="shrink-0 px-6 py-4 border-b border-[#E6E1D6] flex items-center justify-between">
                  <div>
                    <h2 className="font-display text-xl font-semibold text-[#1C1917]">
                      Open Kitchens in {session.city}
                    </h2>
                    <p className="text-xs text-[#57534E]">
                      Pick a restaurant — every item respects the table&apos;s allergen shield
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={handleSwitchMember}
                    className="text-xs text-[#57534E] hover:text-[#1C1917] underline underline-offset-2 cursor-pointer"
                  >
                    Switch member ({guest.display_name})
                  </button>
                </div>
                <div className="flex-1 min-h-0 overflow-y-auto p-6">
                  {loadingMenu && (
                    <p className="text-xs text-[#A8A29E] mb-3">Loading group-safe menu...</p>
                  )}
                  <div className="max-w-4xl mx-auto grid grid-cols-1 md:grid-cols-2 gap-3.5">
                    {session.restaurants.map((rest) => (
                      <div
                        key={rest.id}
                        className="bg-white rounded-2xl border border-[#E6E1D6] hover:border-[#D6CFC2] p-5 flex flex-col justify-between gap-4 transition"
                      >
                        <div className="space-y-1.5">
                          <div className="flex items-start justify-between gap-2">
                            <div>
                              <p className="font-display text-base font-semibold text-[#1C1917]">
                                {rest.name}
                              </p>
                              <span className="inline-block text-[11px] font-medium px-2 py-0.5 rounded-full bg-[#F2EFE9] text-[#57534E] mt-1">
                                {rest.cuisine}
                              </span>
                            </div>
                            <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold bg-[#ECF7F0] text-[#1F7A4C] px-2 py-0.5 rounded-full num-tabular shrink-0">
                              <Star className="w-3 h-3 fill-[#1F7A4C]" />
                              {rest.rating.toFixed(1)}
                            </span>
                          </div>
                          <p className="text-xs text-[#57534E] flex items-center gap-2 num-tabular">
                            <span className="inline-flex items-center gap-1">
                              <Clock className="w-3 h-3 text-[#A8A29E]" />~{rest.eta_mins} min
                            </span>
                            <span>· {rest.matching_safe_dishes_count} safe dishes</span>
                          </p>
                          {rest.sample_dishes.length > 0 && (
                            <p className="text-xs text-[#A8A29E] line-clamp-1">
                              {rest.sample_dishes.map((d) => d.name).join(", ")}
                            </p>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => void loadMenu(rest.id, guest.display_name)}
                          className="w-full text-xs font-semibold bg-[#1C1917] hover:bg-[#D94E2A] text-white py-2.5 rounded-xl transition cursor-pointer"
                        >
                          View Safe Menu
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            )}
          </section>

          {/* Right Pane: White Shared Cart Dock */}
          <aside className="hidden lg:flex w-[360px] xl:w-[390px] shrink-0 bg-white border-l border-[#E6E1D6] flex-col min-h-0">
            <div className="shrink-0 px-5 py-4 border-b border-[#E6E1D6] flex items-center justify-between">
              <div className="flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-[#D94E2A]" strokeWidth={1.8} />
                <h2 className="text-sm font-semibold text-[#1C1917]">Shared Cart</h2>
              </div>
              <span className="text-sm font-semibold text-[#1C1917] num-tabular">
                ₹{session.cart.total_inr}
              </span>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto px-5 divide-y divide-[#F2EFE9]">
              {session.cart.is_empty ? (
                <p className="text-xs text-[#A8A29E] py-12 text-center">
                  No items yet. Add safe dishes to {session.host_name}&apos;s cart.
                </p>
              ) : (
                session.cart.items.map((item) => {
                  const isMine =
                    Boolean(guest) &&
                    Boolean(item.added_by_name) &&
                    item.added_by_name!.trim().toLowerCase() ===
                      guest!.display_name.trim().toLowerCase();
                  return (
                    <div key={item.item_id} className="py-3.5 space-y-2.5 text-xs">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-start gap-2 min-w-0">
                          <div className="mt-0.5">
                            <DietDot vegType={item.veg_type} />
                          </div>
                          <div className="min-w-0">
                            <p className="text-[13px] font-medium text-[#1C1917] leading-snug">
                              <span className="text-[#57534E] num-tabular">{item.quantity}×</span>{" "}
                              {item.dish_name}
                            </p>
                            <span
                              className={`inline-block mt-1 text-[10px] font-medium px-2 py-0.5 rounded-full ${
                                item.added_by_name
                                  ? "bg-[#FDF0EC] text-[#D94E2A]"
                                  : "bg-[#F2EFE9] text-[#57534E]"
                              }`}
                            >
                              {item.added_by_name ? `Added by ${item.added_by_name}` : "Host"}
                            </span>
                          </div>
                        </div>
                        <span className="text-[13px] font-semibold text-[#1C1917] num-tabular shrink-0">
                          ₹{item.line_total_inr}
                        </span>
                      </div>

                      {isMine && (
                        <div className="pl-5.5">
                          <div className="inline-flex items-center rounded-full border border-[#E6E1D6] bg-[#FAF8F4]">
                            <button
                              type="button"
                              disabled={busyItemId === item.item_id}
                              onClick={() =>
                                void handlePatchItem(item.item_id, Math.max(0, item.quantity - 1))
                              }
                              className="p-1.5 text-[#57534E] hover:text-[#1C1917] disabled:opacity-40 cursor-pointer"
                              aria-label="Decrease quantity"
                            >
                              <Minus className="w-3 h-3" />
                            </button>
                            <span className="px-2.5 text-xs font-semibold text-[#1C1917] num-tabular">
                              {item.quantity}
                            </span>
                            <button
                              type="button"
                              disabled={busyItemId === item.item_id}
                              onClick={() => void handlePatchItem(item.item_id, item.quantity + 1)}
                              className="p-1.5 text-[#57534E] hover:text-[#1C1917] disabled:opacity-40 cursor-pointer"
                              aria-label="Increase quantity"
                            >
                              <Plus className="w-3 h-3" />
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>

            {session.per_person_split.length > 0 && (
              <div className="shrink-0 px-5 py-3.5 border-t border-[#E6E1D6] bg-[#FAF8F4]/60 space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#57534E]">
                  Per-Person Split
                </p>
                {session.per_person_split.map((row) => (
                  <div
                    key={row.name}
                    className="flex items-center justify-between text-xs text-[#57534E]"
                  >
                    <span>
                      {row.name}{" "}
                      <span className="text-[10px] text-[#A8A29E] num-tabular">
                        (₹{row.subtotal_inr} + ₹{row.delivery_share_inr})
                      </span>
                    </span>
                    <span className="font-semibold text-[#1C1917] num-tabular">
                      ₹{row.total_inr}
                    </span>
                  </div>
                ))}
              </div>
            )}

            <div className="shrink-0 px-5 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] border-t border-[#E6E1D6] bg-[#FDF0EC]/70 text-[11px] font-medium text-[#9A3412] text-center">
              Only {session.host_name} can preview &amp; place the order — your items sync live.
            </div>
          </aside>
        </main>
      )}

      {/* Mobile Shared Cart Slide-Over Drawer */}
      {mobileCartOpen && !placed && (
        <div
          className="lg:hidden fixed inset-0 z-40 bg-[#1C1917]/35 backdrop-blur-[2px] flex justify-end"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileCartOpen(false);
          }}
        >
          <div className="w-full max-w-[380px] h-[100dvh] bg-white border-l border-[#E6E1D6] flex flex-col shadow-2xl">
            <div className="shrink-0 px-4 py-3 border-b border-[#E6E1D6] flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-[#D94E2A]" strokeWidth={1.8} />
                <h2 className="text-sm font-semibold text-[#1C1917]">Shared Cart</h2>
                <span className="text-xs font-semibold text-[#57534E] num-tabular">
                  · ₹{session.cart.total_inr}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setMobileCartOpen(false)}
                className="w-10 h-10 flex items-center justify-center rounded-full text-[#57534E] hover:bg-[#F2EFE9] cursor-pointer"
                aria-label="Close shared cart"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 min-h-0 overflow-y-auto px-4 divide-y divide-[#F2EFE9]">
              {session.cart.is_empty ? (
                <p className="text-xs text-[#A8A29E] py-12 text-center">
                  No items yet. Add safe dishes to {session.host_name}&apos;s cart.
                </p>
              ) : (
                session.cart.items.map((item) => {
                  const isMine =
                    Boolean(guest) &&
                    Boolean(item.added_by_name) &&
                    item.added_by_name!.trim().toLowerCase() ===
                      guest!.display_name.trim().toLowerCase();
                  return (
                    <div key={item.item_id} className="py-3.5 space-y-2 text-xs">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-start gap-2 min-w-0">
                          <DietDot vegType={item.veg_type} />
                          <div className="min-w-0">
                            <p className="text-[13px] font-medium text-[#1C1917] leading-snug">
                              {item.quantity}× {item.dish_name}
                            </p>
                            <span
                              className={`inline-block mt-1 text-[10px] font-medium px-2 py-0.5 rounded-full ${
                                item.added_by_name
                                  ? "bg-[#FDF0EC] text-[#D94E2A]"
                                  : "bg-[#F2EFE9] text-[#57534E]"
                              }`}
                            >
                              {item.added_by_name ? `Added by ${item.added_by_name}` : "Host"}
                            </span>
                          </div>
                        </div>
                        <span className="text-[13px] font-semibold text-[#1C1917] num-tabular shrink-0">
                          ₹{item.line_total_inr}
                        </span>
                      </div>
                      {isMine && (
                        <div className="pl-5 inline-flex items-center rounded-full border border-[#E6E1D6] bg-[#FAF8F4]">
                          <button
                            type="button"
                            disabled={busyItemId === item.item_id}
                            onClick={() =>
                              void handlePatchItem(item.item_id, Math.max(0, item.quantity - 1))
                            }
                            className="w-9 h-9 flex items-center justify-center text-[#57534E]"
                          >
                            <Minus className="w-3.5 h-3.5" />
                          </button>
                          <span className="px-2 text-xs font-semibold text-[#1C1917] num-tabular">
                            {item.quantity}
                          </span>
                          <button
                            type="button"
                            disabled={busyItemId === item.item_id}
                            onClick={() => void handlePatchItem(item.item_id, item.quantity + 1)}
                            className="w-9 h-9 flex items-center justify-center text-[#57534E]"
                          >
                            <Plus className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
            {session.per_person_split.length > 0 && (
              <div className="shrink-0 px-4 py-3 border-t border-[#E6E1D6] bg-[#FAF8F4]/60 space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#57534E]">
                  Per-Person Split
                </p>
                {session.per_person_split.map((row) => (
                  <div key={row.name} className="flex items-center justify-between text-xs">
                    <span className="text-[#57534E]">{row.name}</span>
                    <span className="font-semibold text-[#1C1917] num-tabular">₹{row.total_inr}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="shrink-0 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] border-t border-[#E6E1D6] bg-[#FDF0EC]/70 text-[11px] font-medium text-[#9A3412] text-center">
              Only {session.host_name} can preview &amp; place the order.
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
