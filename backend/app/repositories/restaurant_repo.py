"""Raw parameterized SQL repository for restaurants and dishes with warm in-memory catalog cache."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from psycopg_pool import AsyncConnectionPool

perf_logger = logging.getLogger("twiggy.perf")

_TYPO_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bbiriyani(?:s)?\b", re.IGNORECASE), "biryani"),
    (re.compile(r"\bbriyani(?:s)?\b", re.IGNORECASE), "biryani"),
    (re.compile(r"\bbiryany(?:s)?\b", re.IGNORECASE), "biryani"),
    (re.compile(r"\bbiriani(?:s)?\b", re.IGNORECASE), "biryani"),
    (re.compile(r"\bpanner(?:s)?\b", re.IGNORECASE), "paneer"),
    (re.compile(r"\bpanir(?:s)?\b", re.IGNORECASE), "paneer"),
    (re.compile(r"\bchh?olle\b", re.IGNORECASE), "chole"),
    (re.compile(r"\bchhole\b", re.IGNORECASE), "chole"),
    (re.compile(r"\bbhaturey\b", re.IGNORECASE), "bhature"),
    (re.compile(r"\bbhatura\b", re.IGNORECASE), "bhature"),
    (re.compile(r"\bmasla\b", re.IGNORECASE), "masala"),
    (re.compile(r"\bmasalla\b", re.IGNORECASE), "masala"),
    (re.compile(r"\bdabelly\b", re.IGNORECASE), "dabeli"),
    (re.compile(r"\bvadapav\b", re.IGNORECASE), "vada pav"),
)


def normalize_food_query(query: str) -> str:
    """Normalize common food spelling typos before matching dishes, cuisines, or names."""
    cleaned = re.sub(r"\s+", " ", query.strip())
    for pattern, replacement in _TYPO_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def is_restaurant_name_match(query: str, restaurant_id: str, restaurant_name: str) -> bool:
    """Return True ONLY when `query` is an intentional restaurant-name/ID lookup.

    Rules:
    (a) `query` contains a digit (e.g. "Spice House 7", "Dosa Co 25", "R007"), OR
    (b) `query` has >= 2 words AND at least 2 words match `restaurant_name`.
    Single-word or generic dish queries (e.g. "biryani", "dosa", "butter chicken")
    never match synthetic restaurant names like "Biryani Express 93".
    """
    q_clean = query.strip()
    if not q_clean:
        return False
    q_lower = q_clean.lower()
    r_name_lower = restaurant_name.lower()
    r_id_lower = restaurant_id.lower()

    if any(ch.isdigit() for ch in q_clean):
        return q_lower == r_id_lower or q_lower in r_name_lower

    q_words = re.findall(r"[a-z0-9]+", q_lower)
    if len(q_words) >= 2:
        r_words = set(re.findall(r"[a-z0-9]+", r_name_lower))
        if len(set(q_words) & r_words) >= 2:
            return True

    return False


@dataclass(frozen=True)
class _CatalogSnapshot:
    restaurants_list: list[dict[str, Any]]
    restaurants_by_id: dict[str, dict[str, Any]]
    dishes_by_restaurant: dict[str, list[dict[str, Any]]]
    dishes_by_id: dict[str, dict[str, Any]]


_catalog_cache: _CatalogSnapshot | None = None


def clear_catalog_cache() -> None:
    """Clear the static in-memory catalog cache (useful for tests or re-seeding)."""
    global _catalog_cache
    _catalog_cache = None


class RestaurantRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def _load_catalog(self) -> _CatalogSnapshot:
        global _catalog_cache
        if _catalog_cache is not None:
            return _catalog_cache

        started = time.perf_counter()
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT id, name, city, cuisine, description, lat, lng,
                           rating, open_hours, is_open, price_band
                    FROM restaurants
                    ORDER BY rating DESC, id ASC
                    """
                )
                restaurants = await cur.fetchall()

                await cur.execute(
                    """
                    SELECT id, restaurant_id, name, veg_type, jain_friendly,
                           spice_level, allergens, price, prep_minutes, rating
                    FROM dishes
                    ORDER BY restaurant_id ASC, rating DESC, price ASC, id ASC
                    """
                )
                dishes = await cur.fetchall()

        restaurants_by_id: dict[str, dict[str, Any]] = {}
        for r in restaurants:
            restaurants_by_id[r["id"]] = r

        dishes_by_restaurant: dict[str, list[dict[str, Any]]] = {}
        dishes_by_id: dict[str, dict[str, Any]] = {}
        for d in dishes:
            dishes_by_id[d["id"]] = d
            dishes_by_restaurant.setdefault(d["restaurant_id"], []).append(d)

        snapshot = _CatalogSnapshot(
            restaurants_list=list(restaurants),
            restaurants_by_id=restaurants_by_id,
            dishes_by_restaurant=dishes_by_restaurant,
            dishes_by_id=dishes_by_id,
        )
        _catalog_cache = snapshot
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info(
            "[perf] catalog_cache loaded restaurants=%d dishes=%d db_ms=%d",
            len(restaurants),
            len(dishes),
            elapsed_ms,
        )
        return snapshot

    async def search_open_restaurants(
        self,
        *,
        city: str,
        query: str | None = None,
        cuisine: str | None = None,
        min_rating: float | None = None,
    ) -> list[dict[str, Any]]:
        catalog = await self._load_catalog()
        city_lower = city.strip().lower()
        cuisine_lower = cuisine.strip().lower() if cuisine else None
        norm_query = normalize_food_query(query) if (query and query.strip()) else None
        q_lower = norm_query.lower() if norm_query else None

        matched: list[dict[str, Any]] = []
        for r in catalog.restaurants_list:
            if not r["is_open"]:
                continue
            if r["city"].lower() != city_lower:
                continue
            if cuisine_lower and cuisine_lower not in r["cuisine"].lower():
                continue
            if min_rating is not None and float(r["rating"]) < min_rating:
                continue
            if q_lower and norm_query:
                name_hit = is_restaurant_name_match(norm_query, r["id"], r["name"])
                cuisine_hit = q_lower == r["cuisine"].lower()
                dish_hit = any(
                    q_lower in d["name"].lower()
                    for d in catalog.dishes_by_restaurant.get(r["id"], [])
                )
                if not (name_hit or cuisine_hit or dish_hit):
                    continue
            matched.append(r)
        return matched

    async def get_open_cuisines_in_city(self, city: str) -> list[str]:
        """Return sorted distinct cuisines served by open restaurants in `city` (from warm cache)."""
        catalog = await self._load_catalog()
        city_lower = city.strip().lower()
        return sorted(
            {
                r["cuisine"]
                for r in catalog.restaurants_list
                if r["is_open"] and r["city"].lower() == city_lower
            }
        )

    async def get_restaurant(self, restaurant_id: str) -> dict[str, Any] | None:
        catalog = await self._load_catalog()
        return catalog.restaurants_by_id.get(restaurant_id)

    async def get_dishes_for_restaurants(self, restaurant_ids: list[str]) -> list[dict[str, Any]]:
        if not restaurant_ids:
            return []
        catalog = await self._load_catalog()
        out: list[dict[str, Any]] = []
        for rid in restaurant_ids:
            out.extend(catalog.dishes_by_restaurant.get(rid, []))
        return out

    async def get_menu_dishes(
        self,
        *,
        restaurant_id: str,
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        search_term: str | None = None,
    ) -> list[dict[str, Any]]:
        catalog = await self._load_catalog()
        s_lower = search_term.strip().lower() if search_term else None
        out: list[dict[str, Any]] = []
        for d in catalog.dishes_by_restaurant.get(restaurant_id, []):
            if max_price is not None and int(d["price"]) > max_price:
                continue
            if min_spice is not None and int(d["spice_level"]) < min_spice:
                continue
            if max_spice is not None and int(d["spice_level"]) > max_spice:
                continue
            if s_lower and s_lower not in d["name"].lower():
                continue
            out.append(d)
        return out

    async def get_dish(self, dish_id: str) -> dict[str, Any] | None:
        catalog = await self._load_catalog()
        return catalog.dishes_by_id.get(dish_id)

    async def get_dish_with_restaurant(
        self, restaurant_id: str, dish_id: str
    ) -> dict[str, Any] | None:
        """Fetch restaurant and dish metadata from the warm catalog cache."""
        catalog = await self._load_catalog()
        r = catalog.restaurants_by_id.get(restaurant_id)
        if r is None:
            return None
        d = catalog.dishes_by_id.get(dish_id)
        if d is not None and d["restaurant_id"] != restaurant_id:
            d = None
        return {
            "restaurant_id": r["id"],
            "restaurant_name": r["name"],
            "restaurant_is_open": r["is_open"],
            "lat": r["lat"],
            "lng": r["lng"],
            "dish_id": d["id"] if d else None,
            "dish_restaurant_id": d["restaurant_id"] if d else None,
            "dish_name": d["name"] if d else None,
            "veg_type": d["veg_type"] if d else None,
            "jain_friendly": d["jain_friendly"] if d else None,
            "spice_level": d["spice_level"] if d else None,
            "allergens": d["allergens"] if d else None,
            "price": d["price"] if d else None,
            "prep_minutes": d["prep_minutes"] if d else None,
            "rating": d["rating"] if d else None,
        }
