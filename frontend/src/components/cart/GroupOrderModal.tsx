import { Check, Copy, ExternalLink, Lock, Shield, Users, X } from "lucide-react";
import { useState } from "react";
import type { GroupSessionHostOut, GroupSessionPublicOut } from "../../types/api";

interface Props {
  session: GroupSessionHostOut | GroupSessionPublicOut | null;
  loading: boolean;
  closing: boolean;
  onClose: () => void;
  onEndSession: () => void;
}

export default function GroupOrderModal({
  session,
  loading,
  closing,
  onClose,
  onEndSession,
}: Props) {
  const [copied, setCopied] = useState(false);

  const shareUrl = session ? `${window.location.origin}/group/${session.code}` : "";

  async function handleCopy() {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-[#1C1917]/35 backdrop-blur-[3px] p-0 sm:p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-md max-h-[92dvh] flex flex-col bg-white rounded-t-3xl sm:rounded-2xl border border-[#E6E1D6] shadow-[0_24px_60px_rgba(28,25,23,0.16)] overflow-hidden">
        <div className="shrink-0 px-5 sm:px-6 py-4 border-b border-[#E6E1D6] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-full bg-[#FDF0EC] text-[#D94E2A] flex items-center justify-center">
              <Users className="w-4 h-4" />
            </div>
            <div>
              <h2 className="font-display text-base font-semibold text-[#1C1917] leading-tight">
                Group Order
              </h2>
              <p className="text-[11px] text-[#57534E]">
                One shared cart with combined allergen shields
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-[#A8A29E] hover:text-[#1C1917] w-10 h-10 -mr-2 flex items-center justify-center rounded-lg transition cursor-pointer"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-5 sm:p-6 pb-[max(1.25rem,env(safe-area-inset-bottom))] space-y-5">
          {loading || !session ? (
            <div className="py-8 text-center text-xs text-[#A8A29E]">
              Starting shared cart session...
            </div>
          ) : (
            <>
              <div className="rounded-2xl bg-[#FAF8F4] border border-[#E6E1D6] p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-medium text-[#57534E]">
                    Share link (works in Incognito)
                  </span>
                  <span className="text-xs font-mono-tech font-medium text-[#1C1917] bg-white px-2 py-0.5 rounded-full border border-[#E6E1D6]">
                    {session.code}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    readOnly
                    value={shareUrl}
                    className="flex-1 min-w-0 min-h-[44px] text-base sm:text-xs font-mono-tech bg-white border border-[#E6E1D6] rounded-xl px-3 py-2 text-[#57534E]"
                  />
                  <button
                    type="button"
                    onClick={handleCopy}
                    className="min-h-[44px] inline-flex items-center gap-1.5 text-xs font-semibold bg-[#D94E2A] hover:bg-[#C0401E] text-white px-3.5 py-2 rounded-xl cursor-pointer shrink-0 transition"
                  >
                    {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copied ? "Copied" : "Copy"}
                  </button>
                </div>
                <a
                  href={shareUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-[#D94E2A] hover:underline"
                >
                  <ExternalLink className="w-3 h-3" />
                  Open friend view in new tab
                </a>
              </div>

              {(session.cart.restaurant_name || session.cart.restaurant_id) && (
                <div className="flex items-center gap-2 text-xs text-[#57534E] bg-[#F2EFE9] rounded-xl px-3 py-2">
                  <Lock className="w-3.5 h-3.5 text-[#D94E2A] shrink-0" />
                  <span>
                    Group orders share one restaurant &amp; delivery fee — locked to{" "}
                    <strong className="text-[#1C1917]">
                      {session.cart.restaurant_name || session.cart.restaurant_id}
                    </strong>
                    .
                  </span>
                </div>
              )}

              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[#57534E]">
                  <Shield className="w-3.5 h-3.5 text-[#C83232]" />
                  <span>Combined Table Allergens</span>
                </div>
                {session.combined_allergens.length === 0 ? (
                  <p className="text-xs text-[#A8A29E]">No allergens registered yet.</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {session.combined_allergens.map((alg) => (
                      <span
                        key={alg}
                        className="px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-[#FEF2F2] text-[#C83232] border border-[#C83232]/20 capitalize"
                      >
                        No {alg.replace("_", " ")}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-2">
                <p className="text-xs font-medium text-[#57534E]">
                  Joined Friends ({session.participants.length})
                </p>
                {session.participants.length === 0 ? (
                  <p className="text-xs text-[#A8A29E]">
                    Waiting for friends to open the link and join.
                  </p>
                ) : (
                  <ul className="space-y-1.5 max-h-36 overflow-y-auto">
                    {session.participants.map((p) => (
                      <li
                        key={p.id}
                        className="flex items-center justify-between text-xs rounded-xl bg-[#FAF8F4] border border-[#E6E1D6] px-3 py-2"
                      >
                        <span className="font-medium text-[#1C1917]">{p.display_name}</span>
                        <div className="flex items-center gap-1.5">
                          <span className="px-2 py-0.5 rounded-full bg-[#ECF7F0] text-[#1F7A4C] text-[10px] font-medium capitalize">
                            {p.diet}
                          </span>
                          {p.allergens.length > 0 && (
                            <span className="px-2 py-0.5 rounded-full bg-[#FEF2F2] text-[#C83232] text-[10px] font-medium capitalize">
                              No {p.allergens.join(", ")}
                            </span>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="flex items-center justify-between pt-3 border-t border-[#F2EFE9]">
                <span className="text-xs text-[#57534E] num-tabular">
                  {session.cart.items.reduce((acc, i) => acc + i.quantity, 0)} items ·{" "}
                  <strong className="text-[#1C1917]">₹{session.cart.total_inr}</strong>
                </span>
                <button
                  type="button"
                  disabled={closing}
                  onClick={onEndSession}
                  className="text-xs font-medium text-[#C83232] hover:underline disabled:opacity-50 cursor-pointer"
                >
                  {closing ? "Closing..." : "End Session"}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
