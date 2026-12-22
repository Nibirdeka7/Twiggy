import { History, RotateCcw } from "lucide-react";
import type { OrderOut } from "../../types/api";

interface Props {
  orders: OrderOut[];
  onReorder: (prompt: string) => void;
  onSelectTrack: (orderId: string) => void;
  disabled?: boolean;
}

export default function PastOrdersCard({ orders, onReorder, onSelectTrack, disabled }: Props) {
  const recent = orders.slice(0, 3);

  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4">
      <div className="flex items-center gap-2 mb-3">
        <History className="w-4 h-4 text-gray-500" />
        <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500">
          Your Usual
        </h2>
      </div>

      {recent.length === 0 ? (
        <p className="text-xs text-gray-400">
          Your completed orders will appear here for 1-click reorder.
        </p>
      ) : (
        <ul className="space-y-2.5">
          {recent.map((order) => {
            const summary = order.items
              .map((i) => `${i.quantity}x ${i.dish_name} (${i.dish_id})`)
              .join(", ");
            return (
              <li
                key={order.order_id}
                className="border border-gray-100 rounded-lg p-2.5 bg-gray-50/70"
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectTrack(order.order_id)}
                    className="text-left text-xs font-semibold text-gray-900 hover:text-orange-600 cursor-pointer"
                  >
                    {order.restaurant_name}
                  </button>
                  <span className="text-[11px] font-medium text-gray-700">₹{order.total_inr}</span>
                </div>
                <p className="text-[11px] text-gray-500 mt-0.5 line-clamp-2">
                  {order.items.map((i) => `${i.quantity}× ${i.dish_name}`).join(", ")}
                </p>
                <div className="flex items-center justify-between mt-2">
                  <span className="text-[10px] font-medium uppercase tracking-wide text-gray-400">
                    {order.status.replace(/_/g, " ")}
                  </span>
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() =>
                      onReorder(
                        `Reorder my usual from ${order.restaurant_name} (${order.restaurant_id}): ${summary}`,
                      )
                    }
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-orange-600 hover:text-orange-700 disabled:opacity-50 cursor-pointer"
                  >
                    <RotateCcw className="w-3 h-3" />
                    Reorder via Genie
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
