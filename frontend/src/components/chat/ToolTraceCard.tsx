import { AlertTriangle, ChevronDown, ChevronRight, ShieldCheck, Wrench } from "lucide-react";
import { useState } from "react";
import type { ToolCallTrace } from "../../types/api";

interface Props {
  trace: ToolCallTrace;
}

export default function ToolTraceCard({ trace }: Props) {
  const [open, setOpen] = useState(false);
  const blocked = trace.status === "blocked" || trace.status === "error";
  const sanitized = (trace.injections_sanitized ?? 0) > 0;

  return (
    <div
      className={`rounded-lg border text-[11px] overflow-hidden ${
        blocked
          ? "border-rose-200 bg-rose-50/70"
          : "border-gray-200 bg-gray-50/80"
      }`}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full px-2.5 py-1.5 flex items-center gap-2 text-left cursor-pointer"
      >
        {open ? (
          <ChevronDown className="w-3 h-3 text-gray-400 shrink-0" />
        ) : (
          <ChevronRight className="w-3 h-3 text-gray-400 shrink-0" />
        )}
        {blocked ? (
          <AlertTriangle className="w-3 h-3 text-rose-600 shrink-0" />
        ) : (
          <Wrench className="w-3 h-3 text-gray-500 shrink-0" />
        )}
        <span className={`font-mono font-medium ${blocked ? "text-rose-700" : "text-gray-800"}`}>
          {trace.name}
        </span>
        <span className="text-gray-400">{trace.latency_ms}ms</span>

        {blocked && (
          <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 font-medium text-[10px]">
            {trace.status}
          </span>
        )}
        {sanitized && (
          <span className="ml-auto inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium text-[10px]">
            <ShieldCheck className="w-3 h-3" />
            Injection sanitized ({trace.injections_sanitized})
          </span>
        )}
      </button>

      {open && (
        <div className="px-3 py-2 border-t border-gray-200/70 bg-white space-y-1.5">
          <div>
            <span className="text-[10px] font-semibold uppercase tracking-wide text-gray-400">
              Arguments
            </span>
            <pre className="mt-0.5 text-[11px] font-mono text-gray-700 overflow-x-auto">
              {JSON.stringify(trace.args, null, 2)}
            </pre>
          </div>
          {trace.error && (
            <div className="text-[11px] text-rose-700 bg-rose-50 border border-rose-200 rounded px-2 py-1">
              {trace.error}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
