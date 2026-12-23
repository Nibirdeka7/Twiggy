"""Live Open-Meteo weather + IST meal-slot recommendation service (30-min city cache)."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.schemas.auth import UserContext

logger = logging.getLogger("twiggy.weather")

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CACHE_TTL_SECS = 1800.0
FALLBACK_CACHE_TTL_SECS = 120.0

try:
    _IST_TZ = ZoneInfo("Asia/Kolkata")
except Exception:  # noqa: BLE001 — Windows without tzdata
    _IST_TZ = timezone(timedelta(hours=5, minutes=30))

_weather_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def clear_weather_cache() -> None:
    """Clear in-memory weather cache (useful for tests)."""
    _weather_cache.clear()


def get_ist_meal_slot(now: datetime | None = None) -> str:
    """Compute IST meal window: Breakfast 06–11, Lunch 11–16, Evening Snacks 16–19, Dinner 19–23, Late Night 23–06."""
    ts = now.astimezone(_IST_TZ) if now is not None else datetime.now(_IST_TZ)
    hour = ts.hour
    if 6 <= hour < 11:
        return "Breakfast"
    if 11 <= hour < 16:
        return "Lunch"
    if 16 <= hour < 19:
        return "Evening Snacks"
    if 19 <= hour < 23:
        return "Dinner"
    return "Late Night"


def map_wmo_code(weather_code: int | None, temp_c: float | None = None) -> tuple[str, str]:
    """Map WMO weather_code (and temperature fallback) to (condition_label, emoji)."""
    if weather_code is not None:
        if weather_code == 0:
            if temp_c is not None and temp_c >= 31:
                return "Humid/Warm", "☀️"
            if temp_c is not None and temp_c <= 20:
                return "Cool", "🌤️"
            return "Clear", "☀️"
        if weather_code in (1, 2, 3):
            return "Partly Cloudy", "⛅"
        if weather_code in (45, 48):
            return "Cool", "🌫️"
        if weather_code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
            return "Rain/Showers", "🌧️"
        if weather_code in (95, 96, 99):
            return "Thunderstorm", "⛈️"
    if temp_c is not None:
        if temp_c >= 31:
            return "Humid/Warm", "☀️"
        if temp_c <= 20:
            return "Cool", "🌬️"
    return "Pleasant", "🍽️"


def _pick_cuisine(
    meal_slot: str,
    condition: str,
    available_cuisines: list[str],
    diet: str,
) -> str | None:
    if not available_cuisines:
        return None
    avail_lower = {c.lower(): c for c in available_cuisines}

    if condition in ("Rain/Showers", "Thunderstorm", "Cool"):
        prefs = ["North Indian", "Street Food", "South Indian", "Chinese", "Biryani"]
    elif condition == "Humid/Warm":
        prefs = ["Healthy", "South Indian", "Street Food", "Chinese", "North Indian"]
    elif meal_slot == "Breakfast":
        prefs = ["South Indian", "Healthy", "Street Food", "North Indian"]
    elif meal_slot == "Evening Snacks":
        prefs = ["Street Food", "South Indian", "Chinese", "Desserts"]
    elif meal_slot == "Lunch":
        prefs = ["North Indian", "South Indian", "Biryani", "Healthy"]
    elif meal_slot == "Late Night":
        prefs = ["Biryani", "Chinese", "Street Food", "North Indian"]
    else:  # Dinner
        prefs = ["North Indian", "Biryani", "Chinese", "South Indian"]

    for p in prefs:
        if p.lower() in avail_lower:
            if diet in ("veg", "jain") and p.lower() == "seafood":
                continue
            return avail_lower[p.lower()]

    for c in available_cuisines:
        if diet in ("veg", "jain") and c.lower() == "seafood":
            continue
        return c
    return available_cuisines[0]


def build_weather_suggestion(
    *,
    city: str,
    temp_c: float | None,
    condition: str,
    emoji: str,
    meal_slot: str,
    diet: str,
    available_cuisines: list[str],
    is_fallback: bool,
) -> dict[str, Any]:
    cuisine = _pick_cuisine(meal_slot, condition, available_cuisines, diet)
    diet_label = {"jain": "Jain", "veg": "veg", "eggetarian": "eggetarian", "nonveg": ""}.get(
        diet, ""
    )
    diet_prefix = f"{diet_label} " if diet_label else ""

    if condition in ("Rain/Showers", "Thunderstorm"):
        vibe = "warm comfort"
    elif condition == "Humid/Warm":
        vibe = "light, fresh"
    elif condition == "Cool":
        vibe = "cozy, hot"
    elif meal_slot == "Breakfast":
        vibe = "crisp morning"
    elif meal_slot == "Evening Snacks":
        vibe = "tasty snack"
    elif meal_slot == "Late Night":
        vibe = "late-night"
    else:
        vibe = "satisfying"

    cuisine_part = f" {cuisine}" if cuisine else ""
    temp_label = f"{round(temp_c)}°C · " if isinstance(temp_c, (int, float)) else ""
    short_cta = f"Suggest {vibe} {diet_prefix}{cuisine or 'food'}".strip().replace("  ", " ")
    badge_text = f"{emoji} {temp_label}{meal_slot} · {short_cta}"
    prompt_weather = (
        f"It's {round(temp_c)}°C ({condition}) in {city}"
        if isinstance(temp_c, (int, float))
        else f"For {meal_slot.lower()} in {city}"
    )
    suggestion_prompt = (
        f"{prompt_weather} — suggest a {vibe} {diet_prefix}{cuisine_part.strip()} "
        f"meal for {meal_slot.lower()}."
    ).replace("  ", " ")

    return {
        "city": city,
        "temp_c": round(temp_c, 1) if isinstance(temp_c, (int, float)) else None,
        "condition": condition,
        "emoji": emoji,
        "meal_slot": meal_slot,
        "badge_text": badge_text,
        "suggestion_prompt": suggestion_prompt,
        "is_fallback": is_fallback,
    }


class WeatherService:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self._http_client = http_client

    async def _fetch_current_weather(
        self, city: str, lat: float, lng: float
    ) -> dict[str, Any]:
        key = city.strip().lower()
        now = time.monotonic()
        cached = _weather_cache.get(key)
        if cached and now < cached[0]:
            return cached[1]

        params = {
            "latitude": lat,
            "longitude": lng,
            "current": "temperature_2m,weather_code,is_day",
            "timezone": "Asia/Kolkata",
        }
        try:
            if self._http_client is not None:
                resp = await self._http_client.get(OPEN_METEO_URL, params=params, timeout=4.0)
            else:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(4.0, connect=2.5)
                ) as client:
                    resp = await client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            current = resp.json().get("current") or {}
            raw_temp = current.get("temperature_2m")
            temp_c = float(raw_temp) if raw_temp is not None else None
            raw_code = current.get("weather_code")
            code = int(raw_code) if raw_code is not None else None
            condition, emoji = map_wmo_code(code, temp_c)
            payload = {
                "temp_c": temp_c,
                "condition": condition,
                "emoji": emoji,
                "is_day": bool(current.get("is_day", 1)),
                "is_fallback": False,
            }
            _weather_cache[key] = (now + WEATHER_CACHE_TTL_SECS, payload)
            return payload
        except Exception as exc:  # noqa: BLE001 — graceful fallback keeps chat resilient
            logger.info("Weather API unavailable for %s (%s); using fallback.", city, exc)
            payload = {
                "temp_c": None,
                "condition": "Pleasant",
                "emoji": "🍽️",
                "is_day": True,
                "is_fallback": True,
            }
            _weather_cache[key] = (now + FALLBACK_CACHE_TTL_SECS, payload)
            return payload

    async def get_context(
        self,
        user: UserContext,
        *,
        available_cuisines: list[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        weather = await self._fetch_current_weather(user.city, user.lat, user.lng)
        meal_slot = get_ist_meal_slot(now)
        return build_weather_suggestion(
            city=user.city,
            temp_c=weather["temp_c"],
            condition=weather["condition"],
            emoji=weather["emoji"],
            meal_slot=meal_slot,
            diet=user.diet,
            available_cuisines=list(available_cuisines or []),
            is_fallback=bool(weather["is_fallback"]),
        )
