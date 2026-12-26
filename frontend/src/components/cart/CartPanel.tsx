import { ChevronDown, ChevronUp, Clock, Lock, MapPin, Minus, Plus, ShoppingBag } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { isAddressMatchingCity } from "../../lib/locations";
import type { CartOut, PerPersonSplitOut } from "../../types/api";
import DietDot from "../common/DietDot";

interface Props {
  cart: CartOut | null;
  updatingItemId: string | null;
  onChangeQuantity: (itemId: string, nextQty: number) => void;
  onPreviewOrder: () => void;
  chatBusy?: boolean;
  hostName?: string;
  city?: string;
  deliveryAddress?: string;
  onEditAddress?: () => void;
  perPersonSplit?: PerPersonSplitOut[];
  isGroupActive?: boolean;
}

export default function CartPanel({
  cart,
  updatingItemId,
  onChangeQuantity,
  onPreviewOrder,
  chatBusy,
  hostName,
  city,
  deliveryAddress,
  onEditAddress,
  perPersonSplit,
  isGroupActive,
}: Props) {
  const [splitOpen, setSplitOpen] = useState(false);
  const [optimisticQty, setOptimisticQty] = useState<Record<string, number>>({});

  // Reconcile optimistic stepper updates whenever authoritative server cart arrives or error completes.
  useEffect(() => {
    setOptimisticQty({});
  }, [cart]);

  useEffect(() => {
    if (!updatingItemId) {
      setOptimisticQty({});
    }
  }, [updatingItemId]);

  const effectiveItems = useMemo(() => {
    if (!cart || cart.is_empty) return [];
    return cart.items
      .map((item) => {
        const nextQty = optimisticQty[item.item_id] ?? item.quantity;
        return {
          ...item,
          quantity: nextQty,
          line_total_inr: item.unit_price_inr * nextQty,
        };
      })
      .filter((item) => item.quantity > 0);
  }, [cart, optimisticQty]);

  const subtotal = useMemo(() => {
    if (!cart || cart.is_empty) return 0;
    if (Object.keys(optimisticQty).length === 0) return cart.subtotal_inr;
    return effectiveItems.reduce((sum, item) => sum + item.line_total_inr, 0);
  }, [cart, optimisticQty, effectiveItems]);

  const deliveryFee = cart?.delivery_fee_inr || 0;
  const total = useMemo(() => {
    if (!cart || cart.is_empty) return 0;
    if (Object.keys(optimisticQty).length === 0) return cart.total_inr;
    return effectiveItems.length > 0 ? subtotal + deliveryFee : 0;
  }, [cart, optimisticQty, effectiveItems.length, subtotal, deliveryFee]);

  const budget = cart?.user_budget_inr || 500;
  const pct = Math.min(100, Math.round((total / Math.max(1, budget)) * 100));
  const overBudget = total > budget;
  const hasGroupAttribution = Boolean(
    isGroupActive ||
      cart?.items.some((i) => Boolean(i.added_by_name)) ||
      (perPersonSplit && perPersonSplit.length > 0),
  );

  function handleOptimisticStep(itemId: string, nextQty: number) {
    setOptimisticQty((prev) => ({ ...prev, [itemId]: nextQty }));
    onChangeQuantity(itemId, nextQty);
  }

  if (!cart || cart.is_empty || effectiveItems.length === 0) {
    return (
      <div className="flex-1 min-h-0 flex flex-col items-center justify-center text-center px-8">
        <div className="w-12 h-12 rounded-2xl bg-[#FAF8F4] border border-[#E6E1D6] flex items-center justify-center mb-3">
          <ShoppingBag className="w-5 h-5 text-[#A8A29E]" strokeWidth={1.6} />
        </div>
        <p className="text-sm font-medium text-[#1C1917]">Your cart is empty</p>
        <p className="text-xs text-[#A8A29E] mt-1 leading-relaxed">
          Ask Genie for a dish or craving to start building your order.
        </p>
      </div>
    );
  }

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Locked Restaurant Header */}
      <div className="shrink-0 px-5 py-3.5 border-b border-[#F2EFE9] bg-[#FAF8F4]/60 space-y-1.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="font-display text-base font-semibold text-[#1C1917] leading-tight truncate">
              {cart.restaurant_name || cart.restaurant_id}
            </h3>
            {hasGroupAttribution && (
              <p className="inline-flex items-center gap-1 text-[11px] font-medium text-[#57534E] mt-0.5">
                <Lock className="w-3 h-3 text-[#D94E2A]" />
                Locked Group Restaurant
              </p>
            )}
          </div>
          <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wide px-2 py-0.5 rounded-full bg-[#ECF7F0] text-[#1F7A4C]">
            Open
          </span>
        </div>

        {cart.eta_mins != null && (
          <div className="flex items-center gap-2 text-[11px] text-[#57534E]">
            <span className="inline-flex items-center gap-1 num-tabular">
              <Clock className="w-3 h-3 text-[#A8A29E]" />~{cart.eta_mins} min delivery
            </span>
          </div>
        )}

        {(() => {
          const trimmedAddr = deliveryAddress?.trim() || "";
          const addrMismatch = Boolean(city && trimmedAddr && !isAddressMatchingCity(trimmedAddr, city));
          return (
            <div className="flex items-start justify-between gap-2 pt-1 text-[11px] text-[#57534E]">
              <div className="flex items-start gap-1.5 min-w-0">
                <MapPin
                  className={`w-3 h-3 shrink-0 mt-0.5 ${
                    addrMismatch ? "text-[#C2410C]" : "text-[#A8A29E]"
                  }`}
                />
                <span className="line-clamp-2 break-words">
                  {addrMismatch ? (
                    <span className="text-[#9A3412] font-medium">
                      Saved address isn&apos;t in {city} — pick a {city} location
                    </span>
                  ) : city ? (
                    <>
                      <strong className="font-medium text-[#1C1917]">{city}</strong>
                      {trimmedAddr ? ` · ${trimmedAddr}` : " · Add address"}
                    </>
                  ) : (
                    trimmedAddr || "No delivery address set"
                  )}
                </span>
              </div>
              {onEditAddress && (
                <button
                  type="button"
                  onClick={onEditAddress}
                  className="text-[#D94E2A] hover:underline font-medium shrink-0 cursor-pointer"
                >
                  {addrMismatch || trimmedAddr ? "Switch" : "Add"}
                </button>
              )}
            </div>
          );
        })()}
      </div>

      {/* Scrollable Clean Item Rows */}
      <ul className="flex-1 min-h-0 overflow-y-auto px-5 divide-y divide-[#F2EFE9]">
        {effectiveItems.map((item) => {
          const busy = updatingItemId === item.item_id;
          return (
            <li key={item.item_id} className="py-3.5 space-y-2.5">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-2 min-w-0">
                  <div className="mt-0.5">
                    <DietDot vegType={item.veg_type} />
                  </div>
                  <div className="min-w-0">
                    <p className="text-[13px] font-medium text-[#1C1917] leading-snug">
                      {item.dish_name}
                    </p>
                    <p className="text-[11px] text-[#A8A29E] mt-0.5 num-tabular">
                      ₹{item.unit_price_inr} each
                      {item.jain_friendly ? " · Jain" : ""}
                    </p>
                    {item.added_by_name ? (
                      <span className="inline-block mt-1.5 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#FDF0EC] text-[#D94E2A]">
                        Added by {item.added_by_name}
                      </span>
                    ) : (
                      hasGroupAttribution && (
                        <span className="inline-block mt-1.5 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#F2EFE9] text-[#57534E]">
                          {hostName ? `${hostName} (Host)` : "Host"}
                        </span>
                      )
                    )}
                  </div>
                </div>
                <span className="text-[13px] font-semibold text-[#1C1917] shrink-0 num-tabular">
                  ₹{item.line_total_inr}
                </span>
              </div>

              <div className="flex items-center justify-between pl-5.5">
                <div className="inline-flex items-center rounded-full border border-[#E6E1D6] bg-[#FAF8F4]">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleOptimisticStep(item.item_id, Math.max(0, item.quantity - 1))}
                    className="w-9 h-9 sm:w-7 sm:h-7 flex items-center justify-center text-[#57534E] hover:text-[#1C1917] disabled:opacity-40 cursor-pointer rounded-l-full"
                    aria-label={`Decrease quantity of ${item.dish_name}`}
                  >
                    <Minus className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                  </button>
                  <span className="px-2.5 text-xs font-semibold text-[#1C1917] num-tabular">
                    {item.quantity}
                  </span>
                  <button
                    type="button"
                    disabled={busy || item.quantity >= 50}
                    onClick={() => handleOptimisticStep(item.item_id, item.quantity + 1)}
                    className="w-9 h-9 sm:w-7 sm:h-7 flex items-center justify-center text-[#57534E] hover:text-[#1C1917] disabled:opacity-40 cursor-pointer rounded-r-full"
                    aria-label={`Increase quantity of ${item.dish_name}`}
                  >
                    <Plus className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                  </button>
                </div>
              </div>
            </li>
          );
        })}
      </ul>

      {/* Pinned Receipt Footer */}
      <div className="shrink-0 border-t border-[#E6E1D6] bg-[#FAF8F4]/55 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] space-y-3">
        <div>
          <div className="flex items-center justify-between text-[11px] mb-1.5">
            <span className="text-[#57534E]">Budget</span>
            <span
              className={`num-tabular font-medium ${
                overBudget ? "text-[#D94E2A]" : "text-[#1F7A4C]"
              }`}
            >
              ₹{total} / ₹{budget}
            </span>
          </div>
          <div className="w-full h-1.5 bg-[#E6E1D6]/70 rounded-full overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-300 ${
                overBudget ? "bg-[#D94E2A]" : "bg-[#1F7A4C]"
              }`}
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>

        <div className="space-y-1 text-[13px]">
          <div className="flex justify-between text-[#57534E]">
            <span>Subtotal</span>
            <span className="num-tabular">₹{subtotal}</span>
          </div>
          <div className="flex justify-between text-[#57534E]">
            <span>Delivery fee</span>
            <span className="num-tabular">₹{deliveryFee}</span>
          </div>
          <div className="flex justify-between items-baseline text-sm font-semibold text-[#1C1917] pt-2 border-t border-dashed border-[#E6E1D6]">
            <span>Total</span>
            <span className="num-tabular">₹{total}</span>
          </div>
        </div>

        {hasGroupAttribution && perPersonSplit && perPersonSplit.length > 0 && (
          <div className="rounded-xl border border-[#E6E1D6] bg-white overflow-hidden">
            <button
              type="button"
              onClick={() => setSplitOpen((prev) => !prev)}
              className="w-full px-3 py-2 flex items-center justify-between text-[11px] font-semibold text-[#57534E] hover:text-[#1C1917] cursor-pointer"
            >
              <span>Per-Person Split ({perPersonSplit.length})</span>
              {splitOpen ? (
                <ChevronUp className="w-3.5 h-3.5 text-[#A8A29E]" />
              ) : (
                <ChevronDown className="w-3.5 h-3.5 text-[#A8A29E]" />
              )}
            </button>
            {splitOpen && (
              <ul className="px-3 pb-2.5 pt-1.5 border-t border-[#F2EFE9] space-y-1.5 text-[11px]">
                {perPersonSplit.map((row) => (
                  <li key={row.name} className="flex items-center justify-between">
                    <span className="text-[#57534E]">
                      {row.name}{" "}
                      <span className="text-[#A8A29E] num-tabular">
                        (₹{row.subtotal_inr}+₹{row.delivery_share_inr})
                      </span>
                    </span>
                    <span className="font-semibold text-[#1C1917] num-tabular">
                      ₹{row.total_inr}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <button
          type="button"
          disabled={chatBusy}
          onClick={onPreviewOrder}
          className="w-full min-h-[44px] bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-50 text-white text-sm font-semibold py-2.5 rounded-xl transition cursor-pointer num-tabular"
        >
          Preview &amp; Checkout · ₹{total}
        </button>
      </div>
    </div>
  );
}
