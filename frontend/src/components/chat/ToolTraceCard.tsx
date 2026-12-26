import { ChevronDown, ChevronRight, ShieldCheck, Wrench } from "lucide-react";
import { useState } from "react";
import type { ToolCallTrace, UsageMeta } from "../../types/api";

interface Props {
  traces: ToolCallTrace[];
  usage?: UsageMeta | null;
}

function formatArgsSummary(args: Record<string, unknown>): string {
  const entries = Object.entries(args || {}).filter(
    ([, val]) => val !== null && val !== undefined && val !== "",
  );
  if (entries.length === 0) return "";
  return entries
    .map(([k, v]) => {
      if (typeof v === "string") return `${k}: "${v.length > 32 ? `${v.slice(0, 32)}…` : v}"`;
      if (typeof v === "boolean" || typeof v === "number") return `${k}: ${String(v)}`;
      return `${k}: ${JSON.stringify(v)}`;
    })
    .join(" · ");
}

function formatCleanStatusNote(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = JSON.parse(trimmed) as {
      error?: string | { message?: string; code?: string };
      message?: string;
    };
    if (typeof parsed.error === "string") return parsed.error;
    if (parsed.error && typeof parsed.error === "object" && parsed.error.message) {
      return parsed.error.message;
    }
    if (parsed.message) return parsed.message;
  } catch {
    // Plain text message already
  }
  return trimmed;
}

function isRealGuardrail(trace: ToolCallTrace): boolean {
  if (trace.internal || trace.kind === "internal_retry") return false;
  if (trace.kind === "guardrail") return true;
  if ((trace.injections_sanitized ?? 0) > 0) return true;
  return trace.status === "blocked";
}

/** Single collapsed MCP telemetry pill + clean human-friendly expandable trace drawer. */
export default function ToolTraceCard({ traces, usage }: Props) {
  const [open, setOpen] = useState(false);

  const visibleTraces = traces.filter((t) => !t.internal && t.kind !== "internal_retry");
  if (visibleTraces.length === 0) return null;

  const totalMs = visibleTraces.reduce((acc, t) => acc + (t.latency_ms || 0), 0);
  const sanitizedCount = visibleTraces.reduce((acc, t) => acc + (t.injections_sanitized ?? 0), 0);
  const hasGuardrail = visibleTraces.some(isRealGuardrail);

  return (
    <div className="mb-2 max-w-full">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 sm:gap-2 min-h-[34px] max-w-full rounded-full bg-[#F2EFE9]/85 hover:bg-[#F2EFE9] border border-[#E6E1D6] px-3 py-1 text-xs text-[#57534E] transition cursor-pointer flex-wrap"
      >
        <Wrench className="w-3 h-3 text-[#A8A29E] shrink-0" />
        <span className="font-medium num-tabular">
          {visibleTraces.length} MCP {visibleTraces.length === 1 ? "tool" : "tools"} · {totalMs}ms
        </span>

        {sanitizedCount > 0 ? (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#1F7A4C] bg-[#ECF7F0] px-2 py-0.5 rounded-full">
            <ShieldCheck className="w-3 h-3" />
            {sanitizedCount} {sanitizedCount === 1 ? "injection" : "injections"} sanitized
          </span>
        ) : (
          hasGuardrail && (
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#9A3412] bg-[#FFF7ED] border border-[#FDBA74]/40 px-2 py-0.5 rounded-full">
              <ShieldCheck className="w-3 h-3" />
              Guardrail enforced
            </span>
          )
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
            {visibleTraces.map((trace, idx) => {
              const guardrail = isRealGuardrail(trace);
              const argsSummary = formatArgsSummary(trace.args);
              const note = formatCleanStatusNote(trace.error);
              return (
                <li key={`${trace.name}-${idx}`} className="px-3.5 py-2.5 space-y-1 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-mono-tech font-medium text-[#1C1917] truncate">
                        {trace.name}
                      </span>
                      {guardrail && (
                        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-[#FFF7ED] text-[#9A3412] border border-[#FDBA74]/40 font-medium text-[10px] shrink-0">
                          <ShieldCheck className="w-2.5 h-2.5" />
                          {trace.injections_sanitized ? "sanitized" : "guardrail"}
                        </span>
                      )}
                    </div>
                    <span className="font-mono-tech text-[11px] text-[#A8A29E] num-tabular shrink-0">
                      {trace.latency_ms}ms
                    </span>
                  </div>
                  {argsSummary && (
                    <p className="text-[11px] text-[#57534E] truncate" title={argsSummary}>
                      {argsSummary}
                    </p>
                  )}
                  {note && (
                    <p className="text-[11px] text-[#9A3412] bg-[#FFF7ED] border border-[#FDBA74]/30 rounded-lg px-2.5 py-1.5 break-words leading-snug">
                      {note}
                    </p>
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
