import { Flame, Sparkles } from "lucide-react";
import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, setToken } from "../api/client";
import type { DietType } from "../types/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"];
const ALLERGENS = ["peanut", "tree_nut", "gluten", "soy", "dairy", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Egg" },
  { value: "nonveg", label: "Non-Veg" },
];

export default function LoginPage() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function toggleAllergen(item: string) {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item],
    );
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const result =
        tab === "login"
          ? await api.login({ email, password })
          : await api.signup({ name, email, password, city, diet, allergens });
      setToken(result.token);
      navigate("/app", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDemoUser() {
    setError(null);
    setSubmitting(true);
    try {
      const demo = await api.createDemoToken();
      setToken(demo.token);
      navigate("/app", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create demo session");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#FAF8F4] text-[#1C1917] flex items-center justify-center px-5 py-12">
      <div className="w-full max-w-[920px] grid grid-cols-1 md:grid-cols-12 gap-10 items-center">
        {/* Editorial Left Copy */}
        <div className="md:col-span-5 space-y-4">
          <div className="inline-flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-full bg-[#FDF0EC] border border-[#D94E2A]/20 text-[#D94E2A] flex items-center justify-center">
              <Flame className="w-4 h-4" strokeWidth={2.2} />
            </div>
            <span className="font-display text-2xl font-semibold tracking-[-0.015em]">
              Twiggy Genie
            </span>
          </div>
          <h1 className="font-display text-4xl font-semibold leading-[1.15] tracking-[-0.025em] text-[#1C1917]">
            Thoughtful meals, safely ordered by conversation.
          </h1>
          <p className="text-sm leading-relaxed text-[#57534E]">
            Deterministic diet and allergen guardrails enforced on every search, group cart, and checkout — powered by MCP and AWS Bedrock.
          </p>
        </div>

        {/* Clean Elevated Card */}
        <div className="md:col-span-7 bg-white border border-[#E6E1D6] rounded-3xl shadow-[0_12px_40px_rgba(28,25,23,0.06)] p-7 max-w-md w-full md:ml-auto">
          <button
            type="button"
            disabled={submitting}
            onClick={handleDemoUser}
            className="w-full mb-5 inline-flex items-center justify-center gap-2 rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] hover:bg-[#F2EFE9] text-[#1C1917] font-medium text-sm py-2.5 transition disabled:opacity-60 cursor-pointer"
          >
            <Sparkles className="w-4 h-4 text-[#D94E2A]" />
            Try Instant Demo (Bengaluru · Veg · No Peanuts)
          </button>

          <div className="relative mb-5">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-[#F2EFE9]" />
            </div>
            <div className="relative flex justify-center text-[11px] uppercase tracking-[0.06em]">
              <span className="bg-white px-3 text-[#A8A29E]">Or with email</span>
            </div>
          </div>

          <div className="grid grid-cols-2 bg-[#F2EFE9] rounded-xl p-1 mb-5">
            <button
              type="button"
              onClick={() => {
                setTab("login");
                setError(null);
              }}
              className={`py-2 text-xs font-semibold rounded-lg transition cursor-pointer ${
                tab === "login"
                  ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                  : "text-[#57534E] hover:text-[#1C1917]"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("signup");
                setError(null);
              }}
              className={`py-2 text-xs font-semibold rounded-lg transition cursor-pointer ${
                tab === "signup"
                  ? "bg-white text-[#1C1917] shadow-[0_1px_2px_rgba(28,25,23,0.06)]"
                  : "text-[#57534E] hover:text-[#1C1917]"
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {tab === "signup" && (
              <div>
                <label className="block text-xs font-medium text-[#57534E] mb-1">Full Name</label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Aarav Sharma"
                  className="w-full rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3.5 py-2.5 text-sm text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-[#57534E] mb-1">Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3.5 py-2.5 text-sm text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-[#57534E] mb-1">Password</label>
              <input
                type="password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Minimum 6 characters"
                className="w-full rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3.5 py-2.5 text-sm text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
              />
            </div>

            {tab === "signup" && (
              <>
                <div>
                  <label className="block text-xs font-medium text-[#57534E] mb-1">City</label>
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3.5 py-2.5 text-sm text-[#1C1917] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-medium text-[#57534E] mb-1.5">Diet</label>
                  <div className="grid grid-cols-4 gap-1 bg-[#F2EFE9] p-1 rounded-xl">
                    {DIETS.map((d) => (
                      <button
                        key={d.value}
                        type="button"
                        onClick={() => setDiet(d.value)}
                        className={`py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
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
                  <label className="block text-xs font-medium text-[#57534E] mb-1.5">
                    Allergens (optional)
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {ALLERGENS.map((item) => {
                      const active = allergens.includes(item);
                      return (
                        <button
                          key={item}
                          type="button"
                          onClick={() => toggleAllergen(item)}
                          className={`px-2.5 py-1 rounded-full text-xs font-medium border transition cursor-pointer capitalize ${
                            active
                              ? "bg-[#FEF2F2] text-[#C83232] border-[#C83232]/40"
                              : "bg-white text-[#57534E] border-[#E6E1D6] hover:border-[#C83232]/40"
                          }`}
                        >
                          {item.replace("_", " ")}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </>
            )}

            {error && (
              <div className="rounded-xl bg-[#FEF2F2] border border-[#C83232]/25 px-3 py-2 text-xs text-[#C83232]">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full bg-[#D94E2A] hover:bg-[#C0401E] disabled:opacity-60 text-white font-semibold text-sm py-2.5 rounded-xl transition cursor-pointer"
            >
              {submitting ? "Please wait..." : tab === "login" ? "Sign In" : "Create Account"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
