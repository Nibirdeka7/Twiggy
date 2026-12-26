import { AlertTriangle, ChevronDown, ChevronRight, ShieldCheck, Wrench } from "lucide-react";
import { useState } from "react";
import type { ToolCallTrace, UsageMeta } from "../../types/api";

interface Props {
  traces: ToolCallTrace[];
  usage?: UsageMeta | null;
}

/** Single collapsed MCP telemetry pill + expandable JetBrains Mono drawer. */
export default function ToolTraceCard({ traces, usage }: Props) {
  const [open, setOpen] = useState(false);

  if (traces.length === 0) return null;

  const totalMs = traces.reduce((acc, t) => acc + (t.latency_ms || 0), 0);
  const sanitizedCount = traces.reduce((acc, t) => acc + (t.injections_sanitized ?? 0), 0);
  const hasBlocked = traces.some((t) => t.status === "blocked" || t.status === "error");

  return (
    <div className="mb-2 max-w-full">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 sm:gap-2 min-h-[36px] max-w-full rounded-full bg-[#F2EFE9]/85 hover:bg-[#F2EFE9] border border-[#E6E1D6] px-3 py-1.5 text-xs text-[#57534E] transition cursor-pointer flex-wrap"
      >
        <Wrench className="w-3 h-3 text-[#A8A29E] shrink-0" />
        <span className="font-medium num-tabular">
          {traces.length} MCP {traces.length === 1 ? "tool" : "tools"} · {totalMs}ms
        </span>

        {sanitizedCount > 0 && (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#1F7A4C] bg-[#ECF7F0] px-2 py-0.5 rounded-full">
            <ShieldCheck className="w-3 h-3" />
            {sanitizedCount} {sanitizedCount === 1 ? "injection" : "injections"} sanitized
          </span>
        )}

        {hasBlocked && (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#C83232] bg-[#FEF2F2] px-2 py-0.5 rounded-full">
            <AlertTriangle className="w-3 h-3" />
            Guardrail enforced
          </span>
        )}

        {open ? (
          <ChevronDown className="w-3.5 h-3.5 text-[#A8A29E]" />
        ) : (
          <ChevronRight className="w-3.5 h-3.5 text-[#A8A29E]" />
        )}
      </button>

      {open && (
        <div className="mt-2 rounded-2xl bg-white border border-[#E6E1D6] shadow-[0_2px_12px_rgba(28,25,23,0.04)] overflow-hidden">
          <ul className="divide-y divide-[#F2EFE9]">
            {traces.map((trace, idx) => {
              const blocked = trace.status === "blocked" || trace.status === "error";
              return (
                <li key={`${trace.name}-${idx}`} className="p-3.5 space-y-1.5 text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`font-mono-tech font-medium ${
                        blocked ? "text-[#C83232]" : "text-[#1C1917]"
                      }`}
                    >
                      {trace.name}
                    </span>
                    <div className="flex items-center gap-2 shrink-0">
                      {blocked && (
                        <span className="px-1.5 py-0.5 rounded-full bg-[#FEF2F2] text-[#C83232] font-medium text-[10px]">
                          {trace.status}
                        </span>
                      )}
                      <span className="font-mono-tech text-[#A8A29E] num-tabular">
                        {trace.latency_ms}ms
                      </span>
                    </div>
                  </div>
                  <pre className="font-mono-tech text-[11px] text-[#57534E] bg-[#FAF8F4] border border-[#F2EFE9] rounded-lg px-2.5 py-2 overflow-x-auto max-w-full leading-relaxed">
                    {JSON.stringify(trace.args, null, 2)}
                  </pre>
                  {trace.error && (
                    <div className="text-[11px] text-[#C83232] bg-[#FEF2F2] border border-[#C83232]/20 rounded-lg px-2.5 py-1.5 break-words">
                      {trace.error}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>

          {usage && ((usage.input_tokens || 0) > 0 || (usage.output_tokens || 0) > 0) && (
            <div className="px-3.5 py-2 bg-[#FAF8F4] border-t border-[#E6E1D6] flex items-center justify-between text-[11px] font-mono-tech text-[#57534E] num-tabular">
              <span>
                {usage.input_tokens ?? 0} in / {usage.output_tokens ?? 0} out tokens
              </span>
              {typeof usage.est_cost_usd === "number" && (
                <span>${usage.est_cost_usd.toFixed(5)}</span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
