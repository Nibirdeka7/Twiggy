import { AlertTriangle, CheckCircle2, Clock, MapPin } from "lucide-react";
import type { OrderPreviewOut, PreviewCardStatus } from "../../types/api";
import DietDot from "../common/DietDot";

interface Props {
  preview: OrderPreviewOut;
  status?: PreviewCardStatus;
  onConfirm: () => void;
  onEditAddress?: () => void;
  disabled?: boolean;
}

export default function OrderPreviewCard({
  preview,
  status = "active",
  onConfirm,
  onEditAddress,
  disabled,
}: Props) {
  const hasGroupItems = preview.items.some((i) => Boolean(i.added_by_name));
  const isHighValue = Boolean(preview.requires_high_value_reconfirm);
  const isLocked = status !== "active" || Boolean(disabled);

  return (
    <div className="mt-3 w-full max-w-[460px] rounded-2xl bg-white border border-[#E6E1D6] shadow-[0_2px_12px_rgba(28,25,23,0.05)] p-5 space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#A8A29E]">
            Order Receipt Preview
          </p>
          <h3 className="font-display text-lg font-semibold text-[#1C1917] leading-snug truncate mt-0.5">
            {preview.restaurant_name}
          </h3>
        </div>
        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#57534E] bg-[#F2EFE9] px-2.5 py-1 rounded-full shrink-0 num-tabular">
          <Clock className="w-3 h-3 text-[#A8A29E]" />~{preview.eta_mins} min
        </span>
      </div>

      <ul className="space-y-2.5">
        {preview.items.map((item) => (
          <li
            key={item.item_id || `${item.dish_id}-${item.added_by_name ?? "host"}`}
            className="flex items-start justify-between gap-3 text-[13px]"
          >
            <div className="flex items-start gap-2 min-w-0">
              <div className="mt-0.5">
                <DietDot vegType={item.veg_type} />
              </div>
              <div className="min-w-0">
                <p className="text-[#1C1917] font-medium leading-snug">
                  <span className="text-[#57534E] num-tabular">{item.quantity}×</span>{" "}
                  {item.dish_name}
                </p>
                {item.added_by_name ? (
                  <span className="inline-block mt-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#FDF0EC] text-[#D94E2A]">
                    Added by {item.added_by_name}
                  </span>
                ) : (
                  hasGroupItems && (
                    <span className="inline-block mt-1 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#F2EFE9] text-[#57534E]">
                      Host
                    </span>
                  )
                )}
              </div>
            </div>
            <span className="font-medium text-[#1C1917] num-tabular shrink-0">
              ₹{item.line_total_inr}
            </span>
          </li>
        ))}
      </ul>

      <div className="border-t border-dashed border-[#E6E1D6] pt-3 space-y-1.5 text-[13px]">
        <div className="flex justify-between text-[#57534E]">
          <span>Subtotal</span>
          <span className="num-tabular">₹{preview.subtotal_inr}</span>
        </div>
        <div className="flex justify-between text-[#57534E]">
          <span>Delivery fee</span>
          <span className="num-tabular">₹{preview.delivery_fee_inr}</span>
        </div>
        <div className="flex justify-between items-baseline text-[15px] font-semibold text-[#1C1917] pt-1.5">
          <span>Total</span>
          <span className="num-tabular">₹{preview.total_inr}</span>
        </div>
      </div>

      {preview.delivery_address && (
        <div className="flex items-start justify-between gap-2 rounded-xl bg-[#FAF8F4] border border-[#E6E1D6] px-3 py-2 text-xs text-[#57534E]">
          <div className="flex items-start gap-2 min-w-0">
            <MapPin className="w-3.5 h-3.5 text-[#A8A29E] shrink-0 mt-0.5" />
            <span className="break-words leading-snug">{preview.delivery_address}</span>
          </div>
          {onEditAddress && status === "active" && (
            <button
              type="button"
              onClick={onEditAddress}
              className="text-[#D94E2A] hover:underline font-medium shrink-0 cursor-pointer"
            >
              Edit
            </button>
          )}
        </div>
      )}

      {(isHighValue || preview.warning) && (
        <div
          className={`flex items-start gap-2.5 rounded-xl border px-3 py-2.5 text-xs leading-relaxed ${
            isHighValue
              ? "bg-[#FEF2F2] border-[#C83232]/25 text-[#C83232]"
              : "bg-[#FDF0EC] border-[#D94E2A]/25 text-[#9A3412]"
          }`}
        >
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>
            {isHighValue && preview.over_budget
              ? `Total ₹${preview.total_inr} exceeds your ₹${preview.user_budget_inr} budget and the ₹2,000 high-value threshold. Please confirm to place this order.`
              : isHighValue
                ? `Total ₹${preview.total_inr} is above the ₹2,000 high-value threshold. Please confirm to place this order.`
                : preview.warning?.replace(/\s*\(confirm_high_value\s*=\s*true\)/gi, "")}
          </span>
        </div>
      )}

      {status === "placed" ? (
        <div className="w-full min-h-[44px] inline-flex items-center justify-center rounded-full bg-[#ECF7F0] border border-[#1F7A4C]/25 text-[#1F7A4C] font-semibold text-sm py-2.5 select-none">
          ✓ Order Placed
        </div>
      ) : status === "outdated" ? (
        <button
          type="button"
          disabled
          className="w-full min-h-[44px] inline-flex items-center justify-center rounded-xl bg-[#F2EFE9] border border-[#E6E1D6] text-[#A8A29E] font-medium text-sm py-2.5 cursor-not-allowed"
        >
          Preview Outdated
        </button>
      ) : (
        <button
          type="button"
          disabled={isLocked}
          onClick={onConfirm}
          className="w-full min-h-[44px] inline-flex items-center justify-center gap-2 bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-50 text-white font-semibold text-sm py-2.5 rounded-xl transition cursor-pointer disabled:cursor-not-allowed num-tabular"
        >
          <CheckCircle2 className="w-4 h-4" />
          {status === "submitting"
            ? "Confirming..."
            : isHighValue
              ? `Confirm High-Value Order (₹${preview.total_inr})`
              : `Confirm & Place Order (₹${preview.total_inr})`}
        </button>
      )}
    </div>
  );
}
