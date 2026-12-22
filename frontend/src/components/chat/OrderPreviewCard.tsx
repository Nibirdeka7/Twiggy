import { AlertTriangle, CheckCircle2, Clock } from "lucide-react";
import type { OrderPreviewOut } from "../../types/api";

interface Props {
  preview: OrderPreviewOut;
  onConfirm: () => void;
  disabled?: boolean;
}

export default function OrderPreviewCard({ preview, onConfirm, disabled }: Props) {
  return (
    <div className="mt-2 w-full max-w-md rounded-xl border border-orange-200 bg-white shadow-xs overflow-hidden">
      <div className="px-4 py-2.5 bg-orange-50 border-b border-orange-100 flex items-center justify-between">
        <div>
          <p className="text-xs font-semibold text-gray-900">Order Preview</p>
          <p className="text-[11px] text-gray-600">{preview.restaurant_name}</p>
        </div>
        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-orange-700 bg-white border border-orange-200 px-2 py-0.5 rounded-full">
          <Clock className="w-3 h-3" />~{preview.eta_mins} min
        </span>
      </div>

      <div className="p-4 space-y-3 text-xs">
        <ul className="divide-y divide-gray-100">
          {preview.items.map((item) => (
            <li key={item.dish_id} className="py-1.5 flex items-center justify-between gap-2">
              <span className="text-gray-700">
                {item.quantity}× {item.dish_name}{" "}
                <span className="text-gray-400 font-mono text-[10px]">({item.dish_id})</span>
              </span>
              <span className="font-medium text-gray-900">₹{item.line_total_inr}</span>
            </li>
          ))}
        </ul>

        <div className="pt-2 border-t border-gray-100 space-y-1">
          <div className="flex justify-between text-gray-500">
            <span>Subtotal</span>
            <span>₹{preview.subtotal_inr}</span>
          </div>
          <div className="flex justify-between text-gray-500">
            <span>Delivery fee</span>
            <span>₹{preview.delivery_fee_inr}</span>
          </div>
          <div className="flex justify-between text-sm font-bold text-gray-900 pt-1">
            <span>Total</span>
            <span>₹{preview.total_inr}</span>
          </div>
        </div>

        {(preview.requires_high_value_reconfirm || preview.warning) && (
          <div className="flex items-start gap-2 rounded-lg bg-amber-50 border border-amber-200 px-2.5 py-2 text-[11px] text-amber-800">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <span>
              {preview.warning ||
                "High-value order (>₹2,000): requires two explicit confirmations before placing."}
            </span>
          </div>
        )}

        <button
          type="button"
          disabled={disabled}
          onClick={onConfirm}
          className="w-full inline-flex items-center justify-center gap-1.5 bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-white font-medium text-xs py-2 rounded-lg transition cursor-pointer"
        >
          <CheckCircle2 className="w-3.5 h-3.5" />
          Yes, Confirm Order
        </button>
      </div>
    </div>
  );
}
