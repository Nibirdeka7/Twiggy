import { Clock, Minus, Plus, ShoppingBag, Sparkles } from "lucide-react";
import type { CartOut } from "../../types/api";

interface Props {
  cart: CartOut | null;
  updatingItemId: string | null;
  onChangeQuantity: (itemId: string, nextQty: number) => void;
  onPreviewOrder: () => void;
  chatBusy?: boolean;
}

export default function CartPanel({
  cart,
  updatingItemId,
  onChangeQuantity,
  onPreviewOrder,
  chatBusy,
}: Props) {
  const budget = cart?.user_budget_inr || 500;
  const total = cart?.total_inr || 0;
  const pct = Math.min(100, Math.round((total / Math.max(1, budget)) * 100));
  const overBudget = Boolean(cart?.over_budget);

  return (
    <aside className="bg-white border border-gray-200 rounded-xl p-4 flex flex-col h-full min-h-0">
      <div className="flex items-center justify-between pb-3 border-b border-gray-100">
        <div className="flex items-center gap-2">
          <ShoppingBag className="w-4 h-4 text-orange-600" />
          <h2 className="text-sm font-semibold text-gray-900">Live Cart</h2>
        </div>
        {cart?.eta_mins != null && (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-gray-600 bg-gray-100 px-2 py-0.5 rounded-full">
            <Clock className="w-3 h-3" />~{cart.eta_mins} min
          </span>
        )}
      </div>

      {!cart || cart.is_empty ? (
        <div className="flex-1 flex flex-col items-center justify-center text-center px-4">
          <ShoppingBag className="w-8 h-8 text-gray-200 mb-2" />
          <p className="text-sm text-gray-500 font-medium">Your cart is empty</p>
          <p className="text-xs text-gray-400 mt-1">
            Ask Genie for dishes or tap a starter chip to get going.
          </p>
        </div>
      ) : (
        <>
          <div className="py-2.5 border-b border-gray-100 flex items-center justify-between text-xs">
            <span className="font-semibold text-gray-900 truncate">
              {cart.restaurant_name || cart.restaurant_id}
            </span>
            <span className="px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200">
              Open
            </span>
          </div>

          <ul className="flex-1 overflow-y-auto divide-y divide-gray-100 py-1">
            {cart.items.map((item) => {
              const busy = updatingItemId === item.item_id;
              return (
                <li key={item.item_id} className="py-2.5 space-y-1.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-gray-900 truncate">{item.dish_name}</p>
                      <p className="text-[11px] text-gray-400">
                        {item.dish_id} · ₹{item.unit_price_inr} · {item.prep_minutes}m prep
                      </p>
                    </div>
                    <span className="text-xs font-semibold text-gray-900 shrink-0">
                      ₹{item.line_total_inr}
                    </span>
                  </div>

                  <div className="flex items-center justify-between">
                    <div className="inline-flex items-center rounded-lg border border-gray-200 bg-gray-50">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onChangeQuantity(item.item_id, Math.max(0, item.quantity - 1))}
                        className="p-1 text-gray-600 hover:text-gray-900 disabled:opacity-40 cursor-pointer"
                        aria-label={`Decrease quantity of ${item.dish_name}`}
                      >
                        <Minus className="w-3 h-3" />
                      </button>
                      <span className="px-2.5 text-xs font-medium text-gray-900">
                        {item.quantity}
                      </span>
                      <button
                        type="button"
                        disabled={busy || item.quantity >= 50}
                        onClick={() => onChangeQuantity(item.item_id, item.quantity + 1)}
                        className="p-1 text-gray-600 hover:text-gray-900 disabled:opacity-40 cursor-pointer"
                        aria-label={`Increase quantity of ${item.dish_name}`}
                      >
                        <Plus className="w-3 h-3" />
                      </button>
                    </div>
                    {item.jain_friendly && (
                      <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700">
                        Jain
                      </span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>

          <div className="pt-3 border-t border-gray-200 space-y-2.5">
            {/* Budget progress bar */}
            <div>
              <div className="flex items-center justify-between text-[11px] mb-1">
                <span className="text-gray-500">Budget</span>
                <span className={overBudget ? "font-semibold text-rose-600" : "text-gray-600"}>
                  ₹{total} / ₹{budget}
                </span>
              </div>
              <div className="w-full h-1.5 bg-gray-100 rounded-full overflow-hidden">
                <div
                  className={`h-full transition-all ${
                    overBudget ? "bg-rose-500" : "bg-emerald-500"
                  }`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>

            <div className="space-y-1 text-xs">
              <div className="flex justify-between text-gray-500">
                <span>Subtotal</span>
                <span>₹{cart.subtotal_inr}</span>
              </div>
              <div className="flex justify-between text-gray-500">
                <span>Delivery fee</span>
                <span>₹{cart.delivery_fee_inr}</span>
              </div>
              <div className="flex justify-between text-sm font-bold text-gray-900 pt-1">
                <span>Total</span>
                <span>₹{cart.total_inr}</span>
              </div>
            </div>

            <button
              type="button"
              disabled={chatBusy}
              onClick={onPreviewOrder}
              className="w-full inline-flex items-center justify-center gap-1.5 bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white text-xs font-medium py-2.5 rounded-lg transition cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5" />
              Preview Order
            </button>
          </div>
        </>
      )}
    </aside>
  );
}
