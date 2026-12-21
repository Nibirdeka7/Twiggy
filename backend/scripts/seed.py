"""Idempotent seed loader for data/restaurants.json and data/dishes.json (raw SQL)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
DATA_DIR = REPO_ROOT / "data"


def load_env() -> None:
    load_dotenv(REPO_ROOT / ".env", override=False)
    load_dotenv(BACKEND_DIR / ".env", override=False)


def main() -> None:
    load_env()
    direct_url = os.getenv("DATABASE_DIRECT_URL") or os.getenv("DATABASE_URL")
    if not direct_url:
        print("ERROR: DATABASE_DIRECT_URL (or DATABASE_URL) is not set.", file=sys.stderr)
        sys.exit(1)

    restaurants_path = DATA_DIR / "restaurants.json"
    dishes_path = DATA_DIR / "dishes.json"
    restaurants = json.loads(restaurants_path.read_text(encoding="utf-8"))
    dishes = json.loads(dishes_path.read_text(encoding="utf-8"))

    rest_rows = [
        (
            r["id"],
            r["name"],
            r["city"],
            r["cuisine"],
            r.get("description", ""),
            float(r["lat"]),
            float(r["lng"]),
            float(r["rating"]),
            r["open_hours"],
            bool(r["is_open"]),
            int(r["price_band"]),
        )
        for r in restaurants
    ]

    dish_rows = [
        (
            d["id"],
            d["restaurant_id"],
            d["name"],
            d["veg_type"],
            bool(d.get("jain_friendly", False)),
            int(d["spice_level"]),
            list(d.get("allergens") or []),
            int(d["price"]),
            int(d["prep_minutes"]),
            float(d["rating"]),
        )
        for d in dishes
    ]

    with psycopg.connect(direct_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO restaurants (
                    id, name, city, cuisine, description,
                    lat, lng, rating, open_hours, is_open, price_band
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    name        = EXCLUDED.name,
                    city        = EXCLUDED.city,
                    cuisine     = EXCLUDED.cuisine,
                    description = EXCLUDED.description,
                    lat         = EXCLUDED.lat,
                    lng         = EXCLUDED.lng,
                    rating      = EXCLUDED.rating,
                    open_hours  = EXCLUDED.open_hours,
                    is_open     = EXCLUDED.is_open,
                    price_band  = EXCLUDED.price_band
                """,
                rest_rows,
            )

            cur.executemany(
                """
                INSERT INTO dishes (
                    id, restaurant_id, name, veg_type, jain_friendly,
                    spice_level, allergens, price, prep_minutes, rating
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    restaurant_id = EXCLUDED.restaurant_id,
                    name          = EXCLUDED.name,
                    veg_type      = EXCLUDED.veg_type,
                    jain_friendly = EXCLUDED.jain_friendly,
                    spice_level   = EXCLUDED.spice_level,
                    allergens     = EXCLUDED.allergens,
                    price         = EXCLUDED.price,
                    prep_minutes  = EXCLUDED.prep_minutes,
                    rating        = EXCLUDED.rating
                """,
                dish_rows,
            )

            cur.execute("SELECT COUNT(*) FROM restaurants")
            rest_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM dishes")
            dish_count = cur.fetchone()[0]

        conn.commit()

    print(f"Seed complete: {rest_count} restaurants, {dish_count} dishes.")


if __name__ == "__main__":
    main()
