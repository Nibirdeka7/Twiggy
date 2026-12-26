import { CheckCircle2, Loader2, LocateFixed, MapPin } from "lucide-react";
import { ReactNode, useRef, useState } from "react";
import {
  addressMentionsDifferentCity,
  CITY_PRESET_ADDRESSES,
  CUSTOM_ADDRESS_OPTION,
  detectCurrentLocation,
  findPresetCityForAddress,
  SERVICEABLE_CITIES,
  type ServiceableCity,
} from "../../lib/locations";

interface Props {
  city: string;
  address: string;
  onCityChange: (city: ServiceableCity) => void;
  onAddressChange: (address: string) => void;
  required?: boolean;
  rightColumnSlot?: ReactNode;
}

export default function DeliveryAddressPicker({
  city,
  address,
  onCityChange,
  onAddressChange,
  required = true,
  rightColumnSlot,
}: Props) {
  const safeCity: ServiceableCity = (SERVICEABLE_CITIES as readonly string[]).includes(city)
    ? (city as ServiceableCity)
    : "Bengaluru";
  const presets = CITY_PRESET_ADDRESSES[safeCity];

  const [locating, setLocating] = useState(false);
  const [fallbackMode, setFallbackMode] = useState<"none" | "unserviceable" | "error">("none");
  const [detectedCityLabel, setDetectedCityLabel] = useState<string | null>(null);
  const [matchedBadge, setMatchedBadge] = useState<ServiceableCity | null>(null);
  const [selectedArea, setSelectedArea] = useState<string>(() => {
    const trimmed = address.trim();
    if (!trimmed) return "";
    if (presets.includes(trimmed)) return trimmed;
    return CUSTOM_ADDRESS_OPTION;
  });

  const citySelectRef = useRef<HTMLSelectElement | null>(null);
  const addressInputRef = useRef<HTMLTextAreaElement | null>(null);

  async function handleUseLocation() {
    setLocating(true);
    setFallbackMode("none");
    setMatchedBadge(null);
    setDetectedCityLabel(null);
    try {
      const detected = await detectCurrentLocation();
      if (detected.matchedCity) {
        onCityChange(detected.matchedCity);
        onAddressChange(detected.address);
        setMatchedBadge(detected.matchedCity);
        setSelectedArea(
          CITY_PRESET_ADDRESSES[detected.matchedCity].includes(detected.address)
            ? detected.address
            : CUSTOM_ADDRESS_OPTION,
        );
      } else {
        // Never keep an unserviceable city/address as the delivery address.
        onAddressChange("");
        setSelectedArea("");
        setDetectedCityLabel(detected.detectedCity || "your current location");
        setFallbackMode("unserviceable");
        window.setTimeout(() => citySelectRef.current?.focus(), 0);
      }
    } catch {
      setFallbackMode("error");
      window.setTimeout(() => citySelectRef.current?.focus(), 0);
    } finally {
      setLocating(false);
    }
  }

  function handleCitySelectChange(nextCityRaw: string) {
    const nextCity = nextCityRaw as ServiceableCity;
    const nextPresets = CITY_PRESET_ADDRESSES[nextCity];
    const cameFromPreset = findPresetCityForAddress(address) !== null;
    const mentionsOtherCity = addressMentionsDifferentCity(address, nextCity);
    const shouldSyncAddress =
      !address.trim() ||
      cameFromPreset ||
      fallbackMode === "unserviceable" ||
      mentionsOtherCity;

    onCityChange(nextCity);
    setMatchedBadge(null);

    if (shouldSyncAddress) {
      const defaultPreset = nextPresets[0];
      setSelectedArea(defaultPreset);
      onAddressChange(defaultPreset);
    }
  }

  function handleAreaSelectChange(nextArea: string) {
    setSelectedArea(nextArea);
    if (nextArea === CUSTOM_ADDRESS_OPTION) {
      onAddressChange("");
      window.setTimeout(() => addressInputRef.current?.focus(), 0);
    } else if (nextArea) {
      onAddressChange(nextArea);
    }
  }

  function handleAddressTextChange(nextVal: string) {
    onAddressChange(nextVal);
    if (presets.includes(nextVal.trim())) {
      setSelectedArea(nextVal.trim());
    } else {
      setSelectedArea(CUSTOM_ADDRESS_OPTION);
    }
  }

  const areaSelectValue =
    selectedArea === CUSTOM_ADDRESS_OPTION
      ? CUSTOM_ADDRESS_OPTION
      : presets.includes(address.trim())
        ? address.trim()
        : address.trim()
          ? CUSTOM_ADDRESS_OPTION
          : "";

  return (
    <div className="space-y-3">
      {/* Header Row with Location Button */}
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#57534E]">
          <MapPin className="w-3.5 h-3.5 text-[#A8A29E]" />
          Delivery Location
        </span>
        <button
          type="button"
          disabled={locating}
          onClick={() => void handleUseLocation()}
          className="inline-flex items-center gap-1.5 min-h-[34px] px-2.5 rounded-full border border-[#D94E2A]/30 bg-[#FDF0EC] hover:bg-[#D94E2A]/10 text-[11px] font-semibold text-[#D94E2A] disabled:opacity-50 cursor-pointer transition shrink-0"
        >
          {locating ? (
            <Loader2 className="w-3 h-3 animate-spin" />
          ) : (
            <LocateFixed className="w-3 h-3" />
          )}
          {locating ? "Locating..." : "Use Current Location"}
        </button>
      </div>

      {/* Compact Confirmation Badge when matched */}
      {matchedBadge && (
        <div className="inline-flex items-center gap-1.5 rounded-full bg-[#ECF7F0] border border-[#1F7A4C]/25 px-3 py-1 text-[11px] font-medium text-[#1F7A4C]">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
          <span>Delivering to {matchedBadge}</span>
        </div>
      )}

      {/* Clear Inline Callout on Unserviceable City or Geolocation Failure */}
      {fallbackMode !== "none" && (
        <div className="rounded-xl bg-[#FDF0EC] border border-[#D94E2A]/25 px-3 py-2 text-xs text-[#9A3412] leading-snug">
          {fallbackMode === "unserviceable"
            ? `We detected ${detectedCityLabel}, which isn't deliverable yet. Select a delivery city & location below:`
            : "Couldn't access your location. Select a delivery city & location below:"}
        </div>
      )}

      {/* City Selector (+ optional Budget right column) */}
      <div className={rightColumnSlot ? "grid grid-cols-1 sm:grid-cols-2 gap-3" : "space-y-3"}>
        <div>
          <label className="block text-xs font-medium text-[#57534E] mb-1">
            Deliver to (City)
          </label>
          <select
            ref={citySelectRef}
            value={safeCity}
            onChange={(e) => handleCitySelectChange(e.target.value)}
            className="w-full min-h-[44px] rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3 py-2 text-base sm:text-sm text-[#1C1917] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
          >
            {SERVICEABLE_CITIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>
        {rightColumnSlot}
      </div>

      {/* Preset Delivery Location / Area Dropdown */}
      <div>
        <label className="block text-xs font-medium text-[#57534E] mb-1">
          Delivery Location / Area
        </label>
        <select
          value={areaSelectValue}
          onChange={(e) => handleAreaSelectChange(e.target.value)}
          className="w-full min-h-[44px] rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3 py-2 text-base sm:text-sm text-[#1C1917] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60"
        >
          <option value="" disabled>
            Select a deliverable area in {safeCity}...
          </option>
          {presets.map((preset) => (
            <option key={preset} value={preset}>
              {preset}
            </option>
          ))}
          <option value={CUSTOM_ADDRESS_OPTION}>Custom address...</option>
        </select>
      </div>

      {/* Editable Full Delivery Address */}
      <div>
        <label className="block text-xs font-medium text-[#57534E] mb-1">
          Delivery Address
        </label>
        <textarea
          ref={addressInputRef}
          required={required}
          rows={2}
          maxLength={300}
          value={address}
          onChange={(e) => handleAddressTextChange(e.target.value)}
          placeholder="Flat / House No., Building, Area, PIN Code"
          className="w-full min-h-[44px] rounded-xl border border-[#E6E1D6] bg-[#FAF8F4] px-3 py-2.5 text-base sm:text-sm text-[#1C1917] placeholder:text-[#A8A29E] focus:outline-none focus:bg-white focus:border-[#D94E2A]/60 resize-none"
        />
      </div>
    </div>
  );
}
