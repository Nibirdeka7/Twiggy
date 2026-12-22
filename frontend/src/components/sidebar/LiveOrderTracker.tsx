import { CheckCircle2, Clock, PackageCheck, Truck, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { TrackOrderOut } from "../../types/api";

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

interface Props {
  orderId: string | null;
  onOrderStatusChange?: () => void;
}

export default function LiveOrderTracker({ orderId, onOrderStatusChange }: Props) {
  const [order, setOrder] = useState<TrackOrderOut | null>(null);
  const [liveStatus, setLiveStatus] = useState<string | null>(null);
  const [remainingEta, setRemainingEta] = useState<number | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!orderId) {
      setOrder(null);
      setLiveStatus(null);
      setRemainingEta(null);
      return;
    }

    const controller = new AbortController();
    let mounted = true;
    setError(null);

    api
      .trackOrder(orderId)
      .then((snap) => {
        if (!mounted) return;
        setOrder(snap);
        setLiveStatus(snap.status);
        setRemainingEta(snap.remaining_eta_mins);
      })
      .catch(() => {
        if (mounted) setError("Could not load order details.");
      });

    api
      .streamOrderEvents(
        orderId,
        (evt) => {
          if (!mounted) return;
          if (evt.event === "status_update" && evt.data && typeof evt.data === "object") {
            const payload = evt.data as { status?: string; remaining_eta_mins?: number };
            if (payload.status) {
              setLiveStatus(payload.status);
              setOrder((prev) => (prev ? { ...prev, status: payload.status! } : prev));
              onOrderStatusChange?.();
            }
            if (typeof payload.remaining_eta_mins === "number") {
              setRemainingEta(payload.remaining_eta_mins);
            }
          }
        },
        controller.signal,
      )
      .catch(() => {
        // stream aborted or closed
      });

    return () => {
      mounted = false;
      controller.abort();
    };
  }, [orderId, onOrderStatusChange]);

  async function handleCancel() {
    if (!orderId || cancelling) return;
    setCancelling(true);
    setError(null);
    try {
      const res = await api.cancelOrder(orderId);
      setLiveStatus(res.status);
      setOrder((prev) => (prev ? { ...prev, status: res.status } : prev));
      setRemainingEta(0);
      onOrderStatusChange?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to cancel order.");
    } finally {
      setCancelling(false);
    }
  }

  const status = liveStatus || order?.status || null;
  const stageIdx = status ? STAGES.indexOf(status as (typeof STAGES)[number]) : -1;
  const canCancel = status === "PLACED" || status === "ACCEPTED";

  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Truck className="w-4 h-4 text-orange-600" />
          <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500">
            Live Order Tracker
          </h2>
        </div>
        {remainingEta !== null && status !== "DELIVERED" && status !== "CANCELLED" && (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-orange-700 bg-orange-50 border border-orange-200 px-1.5 py-0.5 rounded-full">
            <Clock className="w-3 h-3" />
            {remainingEta}m
          </span>
        )}
      </div>

      {!orderId || !status ? (
        <p className="text-xs text-gray-400">
          Place an order to watch live status updates every 15 seconds.
        </p>
      ) : status === "CANCELLED" ? (
        <div className="flex items-center gap-2 rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
          <XCircle className="w-4 h-4 shrink-0" />
          <span>Order cancelled{order?.restaurant_name ? ` · ${order.restaurant_name}` : ""}</span>
        </div>
      ) : (
        <div className="space-y-3">
          {order && (
            <div className="text-xs text-gray-600 flex items-center justify-between">
              <span className="font-medium text-gray-900 truncate">{order.restaurant_name}</span>
              <span>₹{order.total_inr}</span>
            </div>
          )}

          <ol className="space-y-2">
            {STAGES.map((st, idx) => {
              const reached = stageIdx >= idx;
              const current = stageIdx === idx;
              return (
                <li key={st} className="flex items-center gap-2.5 text-xs">
                  {reached ? (
                    st === "DELIVERED" ? (
                      <PackageCheck className="w-4 h-4 text-emerald-600 shrink-0" />
                    ) : (
                      <CheckCircle2
                        className={`w-4 h-4 shrink-0 ${
                          current ? "text-orange-600" : "text-emerald-600"
                        }`}
                      />
                    )
                  ) : (
                    <span className="w-4 h-4 rounded-full border-2 border-gray-200 shrink-0" />
                  )}
                  <span
                    className={
                      current
                        ? "font-semibold text-gray-900"
                        : reached
                          ? "text-gray-700"
                          : "text-gray-400"
                    }
                  >
                    {STAGE_LABELS[st]}
                  </span>
                </li>
              );
            })}
          </ol>

          <button
            type="button"
            disabled={!canCancel || cancelling}
            onClick={handleCancel}
            className="w-full text-xs font-medium py-1.5 rounded-lg border transition cursor-pointer disabled:cursor-not-allowed disabled:opacity-45 border-rose-200 text-rose-700 hover:bg-rose-50"
          >
            {cancelling
              ? "Cancelling..."
              : canCancel
                ? "Cancel Order"
                : "Cannot cancel after preparing"}
          </button>
        </div>
      )}

      {error && <p className="text-[11px] text-rose-600 mt-2">{error}</p>}
    </div>
  );
}
