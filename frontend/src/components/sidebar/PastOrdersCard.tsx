import { History, RotateCcw } from "lucide-react";
import type { OrderOut } from "../../types/api";

interface Props {
  orders: OrderOut[];
  onReorder: (prompt: string) => void;
  onSelectTrack: (orderId: string) => void;
  disabled?: boolean;
}

export default function PastOrdersCard({ orders, onReorder, onSelectTrack, disabled }: Props) {
  const recent = orders.slice(0, 5);

  return (
    <div className="space-y-2.5">
      <div className="flex items-center gap-2 px-0.5">
        <History className="w-3.5 h-3.5 text-[#A8A29E]" />
        <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#57534E]">
          Your Usual
        </h3>
      </div>

      {recent.length === 0 ? (
        <p className="text-xs text-[#A8A29E] px-0.5">
          Completed orders appear here for quick reordering.
        </p>
      ) : (
        <ul className="space-y-2.5">
          {recent.map((order) => {
            const promptSummary = order.items
              .map((i) => `${i.quantity}x ${i.dish_name} (${i.dish_id})`)
              .join(", ");
            const isDelivered = order.status === "DELIVERED";
            const isCancelled = order.status === "CANCELLED";
            return (
              <li
                key={order.order_id}
                className="rounded-2xl border border-[#E6E1D6] bg-white p-3.5 space-y-2 transition hover:border-[#D6CFC2]"
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectTrack(order.order_id)}
                    className="text-left text-[13px] font-semibold text-[#1C1917] hover:text-[#D94E2A] transition cursor-pointer truncate"
                  >
                    {order.restaurant_name}
                  </button>
                  <span className="text-xs font-semibold text-[#1C1917] num-tabular shrink-0">
                    ₹{order.total_inr}
                  </span>
                </div>

                <p className="text-xs text-[#57534E] line-clamp-2 leading-relaxed">
                  {order.items.map((i) => `${i.quantity}× ${i.dish_name}`).join(", ")}
                </p>

                <div className="flex items-center justify-between pt-1">
                  <span
                    className={`text-[10px] font-medium px-2 py-0.5 rounded-full capitalize ${
                      isDelivered
                        ? "bg-[#ECF7F0] text-[#1F7A4C]"
                        : isCancelled
                          ? "bg-[#FEF2F2] text-[#C83232]"
                          : "bg-[#F2EFE9] text-[#57534E]"
                    }`}
                  >
                    {order.status.replace(/_/g, " ").toLowerCase()}
                  </span>
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() =>
                      onReorder(
                        `Reorder my usual from ${order.restaurant_name} (${order.restaurant_id}): ${promptSummary}`,
                      )
                    }
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-[#57534E] hover:text-[#D94E2A] disabled:opacity-45 px-2 py-1 rounded-lg hover:bg-[#FDF0EC] transition cursor-pointer"
                  >
                    <RotateCcw className="w-3 h-3" />
                    Reorder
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
