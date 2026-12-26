export const SERVICEABLE_CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export type ServiceableCity = (typeof SERVICEABLE_CITIES)[number];

export const SUPPORTED_CITIES = SERVICEABLE_CITIES;

export const CUSTOM_ADDRESS_OPTION = "__custom__";

export const CITY_PRESET_ADDRESSES: Record<ServiceableCity, readonly string[]> = {
  Bengaluru: [
    "12th Main, Indiranagar, Bengaluru 560038",
    "80 Feet Road, Koramangala 4th Block, Bengaluru 560034",
  ],
  Delhi: [
    "B-14, Sector 9, Rohini, New Delhi 110085",
    "M-Block, Greater Kailash 1, New Delhi 110048",
  ],
  Mumbai: [
    "Flat 402, Pali Hill, Bandra West, Mumbai 400050",
    "Hiranandani Gardens, Powai, Mumbai 400076",
  ],
  Hyderabad: [
    "Plot 24, Road No. 36, Jubilee Hills, Hyderabad 500033",
    "Phase 2, HITEC City, Hyderabad 500081",
  ],
  Chennai: [
    "18 Cathedral Road, Gopalapuram, Chennai 600086",
    "2nd Avenue, Anna Nagar, Chennai 600040",
  ],
  Pune: [
    "Flat 301, Lane 6, Koregaon Park, Pune 411001",
    "Baner High Street, Baner, Pune 411045",
  ],
};

const CITY_ALIASES: Record<string, ServiceableCity> = {
  bengaluru: "Bengaluru",
  bangalore: "Bengaluru",
  "bengaluru urban": "Bengaluru",
  mumbai: "Mumbai",
  bombay: "Mumbai",
  "greater mumbai": "Mumbai",
  delhi: "Delhi",
  "new delhi": "Delhi",
  "nct of delhi": "Delhi",
  "north delhi": "Delhi",
  "south delhi": "Delhi",
  "central delhi": "Delhi",
  "east delhi": "Delhi",
  "west delhi": "Delhi",
  hyderabad: "Hyderabad",
  secunderabad: "Hyderabad",
  pune: "Pune",
  poona: "Pune",
  "pimpri-chinchwad": "Pune",
  "pimpri chinchwad": "Pune",
  "pune district": "Pune",
  chennai: "Chennai",
  madras: "Chennai",
};

export interface DetectedLocation {
  address: string;
  matchedCity: ServiceableCity | null;
  detectedCity: string | null;
}

interface NominatimAddress {
  house_number?: string;
  building?: string;
  road?: string;
  neighbourhood?: string;
  suburb?: string;
  city_district?: string;
  city?: string;
  town?: string;
  village?: string;
  county?: string;
  state_district?: string;
  state?: string;
  postcode?: string;
}

export function normalizeServiceableCity(raw: string): ServiceableCity | null {
  const cleaned = raw.trim().toLowerCase();
  if (!cleaned) return null;
  if (CITY_ALIASES[cleaned]) return CITY_ALIASES[cleaned];
  for (const [alias, canonical] of Object.entries(CITY_ALIASES)) {
    if (cleaned.includes(alias)) {
      return canonical;
    }
  }
  return null;
}

export function findPresetCityForAddress(address: string): ServiceableCity | null {
  const trimmed = address.trim();
  if (!trimmed) return null;
  for (const city of SERVICEABLE_CITIES) {
    if (CITY_PRESET_ADDRESSES[city].includes(trimmed)) {
      return city;
    }
  }
  return null;
}

export function addressMentionsDifferentCity(address: string, targetCity: ServiceableCity): boolean {
  const low = address.trim().toLowerCase();
  if (!low) return false;
  for (const [alias, canonical] of Object.entries(CITY_ALIASES)) {
    if (canonical === targetCity) continue;
    if (low.includes(alias)) return true;
  }
  return false;
}

export function isAddressMatchingCity(address: string, city: string): boolean {
  const trimmed = address.trim().toLowerCase();
  if (!trimmed) return false;
  const canonicalCity = normalizeServiceableCity(city);
  if (!canonicalCity) return false;

  for (const [alias, canonical] of Object.entries(CITY_ALIASES)) {
    if (canonical !== canonicalCity) continue;
    const escaped = alias.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (new RegExp(`\\b${escaped}\\b`, "i").test(trimmed)) {
      return true;
    }
  }
  return false;
}

function matchSupportedCity(candidates: (string | undefined)[]): {
  matchedCity: ServiceableCity | null;
  detectedCity: string | null;
} {
  let firstNonEmpty: string | null = null;
  for (const raw of candidates) {
    if (!raw || !raw.trim()) continue;
    const cleaned = raw.trim();
    if (!firstNonEmpty) firstNonEmpty = cleaned;
    const matched = normalizeServiceableCity(cleaned);
    if (matched) {
      return { matchedCity: matched, detectedCity: cleaned };
    }
  }
  return { matchedCity: null, detectedCity: firstNonEmpty };
}

function formatAddress(addr: NominatimAddress, fallbackDisplay?: string): string {
  const parts: string[] = [];
  const line1 = [addr.house_number, addr.building, addr.road].filter(Boolean).join(" ").trim();
  if (line1) parts.push(line1);
  const area = addr.neighbourhood || addr.suburb || addr.city_district;
  if (area && !parts.some((p) => p.toLowerCase().includes(area.toLowerCase()))) {
    parts.push(area);
  }
  const cityOrTown = addr.city || addr.town || addr.village;
  if (cityOrTown && !parts.some((p) => p.toLowerCase().includes(cityOrTown.toLowerCase()))) {
    parts.push(cityOrTown);
  }
  if (addr.state && !parts.some((p) => p.toLowerCase().includes(addr.state!.toLowerCase()))) {
    parts.push(addr.state);
  }
  if (addr.postcode) {
    parts.push(addr.postcode);
  }
  const formatted = parts.join(", ");
  return (formatted || fallbackDisplay || "").slice(0, 300);
}

export function detectCurrentLocation(): Promise<DetectedLocation> {
  if (typeof navigator === "undefined" || !("geolocation" in navigator)) {
    return Promise.reject(
      new Error("Location is not supported by this browser."),
    );
  }

  return new Promise<DetectedLocation>((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        try {
          const { latitude, longitude } = position.coords;
          const url = `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${encodeURIComponent(
            latitude,
          )}&lon=${encodeURIComponent(longitude)}`;
          const resp = await fetch(url, {
            headers: { Accept: "application/json" },
          });
          if (!resp.ok) {
            throw new Error("Could not look up your address.");
          }
          const data = (await resp.json()) as {
            display_name?: string;
            address?: NominatimAddress;
          };
          const addr = data.address ?? {};
          const { matchedCity, detectedCity } = matchSupportedCity([
            addr.city,
            addr.town,
            addr.city_district,
            addr.state_district,
            addr.county,
            addr.state,
          ]);
          const formatted = formatAddress(addr, data.display_name);
          if (!formatted) {
            throw new Error("Address details were empty.");
          }
          resolve({
            address: formatted,
            matchedCity,
            detectedCity,
          });
        } catch (err) {
          reject(
            err instanceof Error
              ? err
              : new Error("Unable to fetch address for your location."),
          );
        }
      },
      (geoErr) => {
        if (geoErr.code === geoErr.PERMISSION_DENIED) {
          reject(new Error("Location permission denied."));
        } else if (geoErr.code === geoErr.TIMEOUT) {
          reject(new Error("Location request timed out."));
        } else {
          reject(new Error("Unable to detect your location."));
        }
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  });
}
