import { Check, Clock, PackageCheck, Truck, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import type { OrderStatusMeta, TrackOrderOut } from "../../types/api";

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
  onStatusTransition?: (meta: OrderStatusMeta) => void;
}

export default function LiveOrderTracker({
  orderId,
  onOrderStatusChange,
  onStatusTransition,
}: Props) {
  const [order, setOrder] = useState<TrackOrderOut | null>(null);
  const [liveStatus, setLiveStatus] = useState<string | null>(null);
  const [remainingEta, setRemainingEta] = useState<number | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lastReportedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!orderId) {
      setOrder(null);
      setLiveStatus(null);
      setRemainingEta(null);
      lastReportedRef.current = null;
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
        lastReportedRef.current = `${orderId}:${snap.status}`;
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

              const key = `${orderId}:${payload.status}`;
              if (lastReportedRef.current !== key) {
                lastReportedRef.current = key;
                onStatusTransition?.({
                  order_id: orderId,
                  status: payload.status,
                  remaining_eta_mins:
                    typeof payload.remaining_eta_mins === "number"
                      ? payload.remaining_eta_mins
                      : undefined,
                });
              }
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
  }, [orderId, onOrderStatusChange, onStatusTransition]);

  async function handleCancel() {
    if (!orderId || cancelling) return;
    setCancelling(true);
    setError(null);
    try {
      const res = await api.cancelOrder(orderId);
      setLiveStatus(res.status);
      setOrder((prev) => (prev ? { ...prev, status: res.status } : prev));
      setRemainingEta(0);
      const key = `${orderId}:${res.status}`;
      if (lastReportedRef.current !== key) {
        lastReportedRef.current = key;
        onStatusTransition?.({
          order_id: orderId,
          status: res.status,
          remaining_eta_mins: 0,
        });
      }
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
  const isPreparingOrLater =
    status === "PREPARING" || status === "OUT_FOR_DELIVERY";

  return (
    <div className="rounded-2xl bg-[#FAF8F4]/70 border border-[#E6E1D6] p-4 space-y-3.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Truck className="w-4 h-4 text-[#1F7A4C]" strokeWidth={1.75} />
          <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#57534E]">
            Live Order
          </h3>
        </div>
        {remainingEta !== null && status !== "DELIVERED" && status !== "CANCELLED" && (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#1F7A4C] bg-[#ECF7F0] px-2 py-0.5 rounded-full num-tabular">
            <Clock className="w-3 h-3" />~{remainingEta} min
          </span>
        )}
      </div>

      {!orderId || !status ? (
        <p className="text-xs text-[#A8A29E] leading-relaxed">
          No active order right now. Placed orders track live right here.
        </p>
      ) : status === "CANCELLED" ? (
        <div className="flex items-center gap-2 rounded-xl bg-[#FEF2F2] border border-[#C83232]/25 px-3 py-2.5 text-xs text-[#C83232]">
          <XCircle className="w-4 h-4 shrink-0" />
          <span>Order cancelled{order?.restaurant_name ? ` · ${order.restaurant_name}` : ""}</span>
        </div>
      ) : (
        <div className="space-y-3.5">
          {order && (
            <div className="flex items-baseline justify-between gap-2">
              <span className="font-display text-sm font-semibold text-[#1C1917] truncate">
                {order.restaurant_name}
              </span>
              <span className="text-xs font-semibold text-[#1C1917] num-tabular shrink-0">
                ₹{order.total_inr}
              </span>
            </div>
          )}

          <ol className="space-y-2.5 relative">
            {STAGES.map((st, idx) => {
              const reached = stageIdx >= idx;
              const current = stageIdx === idx;
              return (
                <li key={st} className="flex items-center gap-2.5 text-xs">
                  {reached ? (
                    st === "DELIVERED" ? (
                      <span className="w-4 h-4 rounded-full bg-[#1F7A4C] text-white flex items-center justify-center shrink-0">
                        <PackageCheck className="w-2.5 h-2.5" />
                      </span>
                    ) : (
                      <span
                        className={`w-4 h-4 rounded-full flex items-center justify-center shrink-0 ${
                          current
                            ? "bg-[#1F7A4C] text-white ring-4 ring-[#ECF7F0]"
                            : "bg-[#1F7A4C] text-white"
                        }`}
                      >
                        <Check className="w-2.5 h-2.5" strokeWidth={2.5} />
                      </span>
                    )
                  ) : (
                    <span className="w-4 h-4 rounded-full border border-[#D6CFC2] bg-white shrink-0" />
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

          {canCancel ? (
            <button
              type="button"
              disabled={cancelling}
              onClick={handleCancel}
              className="w-full text-xs font-medium py-2 rounded-xl border border-[#C83232]/30 bg-white text-[#C83232] hover:bg-[#FEF2F2] disabled:opacity-50 transition cursor-pointer"
            >
              {cancelling ? "Cancelling..." : "Cancel Order"}
            </button>
          ) : isPreparingOrLater ? (
            <p className="text-[11px] text-[#A8A29E] text-center pt-0.5">
              Kitchen is preparing your food
            </p>
          ) : null}
        </div>
      )}

      {error && <p className="text-[11px] text-[#C83232]">{error}</p>}
    </div>
  );
}
