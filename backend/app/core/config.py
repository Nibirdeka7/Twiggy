"""Application configuration and verified dataset city centroids."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_ROOT = BACKEND_DIR.parent

# Derived directly from data/restaurants.json (mean lat/lng per city, 20 restaurants each).
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.5871),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}

DEFAULT_CITY = "Bengaluru"


def get_city_centroid(city: str) -> tuple[float, float]:
    """Return (lat, lng) for a known city (case-insensitive), defaulting to Bengaluru."""
    normalized = city.strip().lower()
    for name, coords in CITY_CENTROIDS.items():
        if name.lower() == normalized:
            return coords
    return CITY_CENTROIDS[DEFAULT_CITY]


def canonicalize_city(city: str) -> str:
    """Normalize city casing to match dataset values when known."""
    cleaned = city.strip()
    lowered = cleaned.lower()
    for name in CITY_CENTROIDS:
        if name.lower() == lowered:
            return name
    return cleaned or DEFAULT_CITY


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    database_direct_url: str = ""

    aws_region: str = ""
    bedrock_model_id: str = ""
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_session_token: str | None = None
    aws_profile: str | None = None

    mcp_internal_url: str = "http://127.0.0.1:8000/mcp"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
