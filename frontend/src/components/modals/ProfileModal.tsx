import { Check, Shield, X } from "lucide-react";
import { FormEvent, useState } from "react";
import { api } from "../../api/client";
import DeliveryAddressPicker from "../common/DeliveryAddressPicker";
import { isAddressMatchingCity, SERVICEABLE_CITIES, type ServiceableCity } from "../../lib/locations";
import type { DietType, UserContext } from "../../types/api";

const ALLERGENS = ["peanut", "tree_nut", "gluten", "soy", "dairy", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Egg" },
  { value: "nonveg", label: "Non-Veg" },
];

interface Props {
  user: UserContext;
  onClose: () => void;
  onUpdated: (next: UserContext) => void;
}

export default function ProfileModal({ user, onClose, onUpdated }: Props) {
  const [city, setCity] = useState<ServiceableCity>(
    (SERVICEABLE_CITIES as readonly string[]).includes(user.city)
      ? (user.city as ServiceableCity)
      : "Bengaluru",
  );
  const [address, setAddress] = useState(user.address || "");
  const [diet, setDiet] = useState<DietType>(user.diet);
  const [allergens, setAllergens] = useState<string[]>(user.allergens);
  const [budget, setBudget] = useState(String(user.default_budget));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggleAllergen(item: string) {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item],
    );
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    const parsedBudget = Number(budget);
    if (!Number.isFinite(parsedBudget) || parsedBudget < 50) {
      setError("Budget must be at least ₹50.");
      return;
    }
    if (!address.trim()) {
      setError("Please select or enter a delivery address.");
      return;
    }
    if (!isAddressMatchingCity(address, city)) {
      setError(`Your delivery address isn't in ${city}. Select a ${city} location to save.`);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const updated = await api.patchProfile({
        city,
        address: address.trim(),
        diet,
        allergens,
        default_budget: Math.round(parsedBudget),
      });
      onUpdated(updated);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save profile.");
    } finally {
      setSaving(false);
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
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-full bg-[#ECF7F0] text-[#1F7A4C] flex items-center justify-center shrink-0">
              <Shield className="w-4 h-4" />
            </div>
            <div className="min-w-0">
              <h2 className="font-display text-base font-semibold text-[#1C1917] leading-tight">
                Profile &amp; Guardrails
              </h2>
              <p className="text-[11px] text-[#57534E] truncate">
                Enforced deterministically on every search &amp; order
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-[#A8A29E] hover:text-[#1C1917] w-10 h-10 -mr-2 flex items-center justify-center rounded-lg transition cursor-pointer shrink-0"
            aria-label="Close profile modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form
          onSubmit={handleSave}
          className="flex-1 min-h-0 overflow-y-auto p-5 sm:p-6 space-y-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
        >
          <DeliveryAddressPicker
            city={city}
            address={address}
            onCityChange={setCity}
            onAddressChange={setAddress}
            required
            rightColumnSlot={
              <div>
                <label className="block text-xs font-medium text-[#57534E] mb-1">
                  Budget per order (₹)
                </label>
                <input
                  type="number"
                  min={50}
                  max={50000}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  className="w-full min-h-[44px] rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3 py-2 text-base sm:text-sm text-[#1C1917] num-tabular focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
                />
              </div>
            }
          />

          <div>
            <label className="block text-xs font-medium text-[#57534E] mb-2">Dietary Preference</label>
            <div className="grid grid-cols-4 gap-1.5 bg-[#F2EFE9] p-1 rounded-xl">
              {DIETS.map((d) => (
                <button
                  key={d.value}
                  type="button"
                  onClick={() => setDiet(d.value)}
                  className={`min-h-[40px] py-2 rounded-lg text-xs font-medium transition cursor-pointer ${
                    diet === d.value
                      ? "bg-[#1F7A4C] text-white shadow-xs"
                      : "text-[#57534E] hover:text-[#1C1917]"
                  }`}
                >
                  {d.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-[#57534E] mb-2">
              Allergen Restrictions
            </label>
            <div className="flex flex-wrap gap-2">
              {ALLERGENS.map((item) => {
                const active = allergens.includes(item);
                return (
                  <button
                    key={item}
                    type="button"
                    onClick={() => toggleAllergen(item)}
                    className={`min-h-[36px] px-3 py-1.5 rounded-full text-xs font-medium border transition cursor-pointer capitalize ${
                      active
                        ? "bg-[#FEF2F2] text-[#C83232] border-[#C83232]/40"
                        : "bg-white text-[#57534E] border-[#E6E1D6] hover:border-[#C83232]/40"
                    }`}
                  >
                    {active ? `No ${item.replace("_", " ")}` : item.replace("_", " ")}
                  </button>
                );
              })}
            </div>
          </div>

          {error && (
            <div className="rounded-xl bg-[#FEF2F2] border border-[#C83232]/25 px-3 py-2 text-xs text-[#C83232] break-words">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2.5 pt-2 border-t border-[#F2EFE9]">
            <button
              type="button"
              onClick={onClose}
              className="min-h-[44px] px-4 py-2 rounded-xl text-xs font-medium text-[#57534E] hover:text-[#1C1917] hover:bg-[#F2EFE9] transition cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="min-h-[44px] inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-55 text-white text-xs font-semibold transition cursor-pointer"
            >
              <Check className="w-3.5 h-3.5" />
              {saving ? "Saving..." : "Save Guardrails"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
