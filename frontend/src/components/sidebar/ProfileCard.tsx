import { Check, Pencil, ShieldAlert, X } from "lucide-react";
import { FormEvent, useState } from "react";
import { api } from "../../api/client";
import type { DietType, UserContext } from "../../types/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"];
const ALLERGENS = ["peanut", "tree_nut", "gluten", "soy", "dairy", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-Veg" },
];

interface Props {
  user: UserContext;
  onUpdated: (next: UserContext) => void;
}

export default function ProfileCard({ user, onUpdated }: Props) {
  const [editing, setEditing] = useState(false);
  const [city, setCity] = useState(user.city);
  const [diet, setDiet] = useState<DietType>(user.diet);
  const [allergens, setAllergens] = useState<string[]>(user.allergens);
  const [budget, setBudget] = useState(String(user.default_budget));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function startEdit() {
    setCity(user.city);
    setDiet(user.diet);
    setAllergens(user.allergens);
    setBudget(String(user.default_budget));
    setError(null);
    setEditing(true);
  }

  function toggleAllergen(item: string) {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item],
    );
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    const parsedBudget = Number(budget);
    if (!Number.isFinite(parsedBudget) || parsedBudget <= 0) {
      setError("Budget must be a positive number.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const updated = await api.patchProfile({
        city,
        diet,
        allergens,
        default_budget: Math.round(parsedBudget),
      });
      onUpdated(updated);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 text-orange-600" />
          <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500">
            Profile &amp; Guardrails
          </h2>
        </div>
        {!editing && (
          <button
            type="button"
            onClick={startEdit}
            className="inline-flex items-center gap-1 text-xs text-gray-500 hover:text-gray-900 cursor-pointer"
          >
            <Pencil className="w-3 h-3" />
            Edit
          </button>
        )}
      </div>

      {!editing ? (
        <div className="space-y-2.5 text-sm">
          <div className="flex items-center justify-between">
            <span className="text-gray-500 text-xs">City</span>
            <span className="font-medium text-gray-900 text-xs">{user.city}</span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-gray-500 text-xs">Diet</span>
            <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200 capitalize">
              {user.diet}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-gray-500 text-xs">Budget</span>
            <span className="font-medium text-gray-900 text-xs">₹{user.default_budget}</span>
          </div>
          <div>
            <span className="text-gray-500 text-xs block mb-1.5">Allergens</span>
            {user.allergens.length === 0 ? (
              <span className="text-xs text-gray-400">None set</span>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {user.allergens.map((a) => (
                  <span
                    key={a}
                    className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-50 text-rose-700 border border-rose-200"
                  >
                    {a}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : (
        <form onSubmit={handleSave} className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[11px] text-gray-500 mb-1">City</label>
              <select
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-xs bg-white focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] text-gray-500 mb-1">Diet</label>
              <select
                value={diet}
                onChange={(e) => setDiet(e.target.value as DietType)}
                className="w-full rounded-lg border border-gray-300 px-2 py-1.5 text-xs bg-white focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                {DIETS.map((d) => (
                  <option key={d.value} value={d.value}>
                    {d.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-[11px] text-gray-500 mb-1">Budget (₹)</label>
            <input
              type="number"
              min={50}
              max={50000}
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              className="w-full rounded-lg border border-gray-300 px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-orange-500"
            />
          </div>

          <div>
            <label className="block text-[11px] text-gray-500 mb-1">Allergens</label>
            <div className="flex flex-wrap gap-1">
              {ALLERGENS.map((item) => {
                const active = allergens.includes(item);
                return (
                  <button
                    key={item}
                    type="button"
                    onClick={() => toggleAllergen(item)}
                    className={`px-2 py-0.5 rounded-full text-[10px] border transition cursor-pointer ${
                      active
                        ? "bg-rose-600 text-white border-rose-600"
                        : "bg-white text-gray-600 border-gray-300 hover:border-rose-400"
                    }`}
                  >
                    {item}
                  </button>
                );
              })}
            </div>
          </div>

          {error && <p className="text-[11px] text-rose-600">{error}</p>}

          <div className="flex items-center gap-2 pt-1">
            <button
              type="submit"
              disabled={saving}
              className="flex-1 inline-flex items-center justify-center gap-1 bg-orange-600 hover:bg-orange-700 disabled:opacity-60 text-white text-xs font-medium py-1.5 rounded-lg cursor-pointer"
            >
              <Check className="w-3.5 h-3.5" />
              {saving ? "Saving..." : "Save"}
            </button>
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="inline-flex items-center justify-center p-1.5 border border-gray-300 rounded-lg text-gray-500 hover:text-gray-900 cursor-pointer"
              aria-label="Cancel"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
