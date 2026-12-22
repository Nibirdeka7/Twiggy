"""Shared restaurant and menu service used identically by REST and MCP."""

from __future__ import annotations

from app.core.exceptions import DomainError
from app.guardrails.diet import effective_diet
from app.guardrails.engine import GuardrailEngine
from app.guardrails.injection import sanitize_catalog_text_with_count
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.restaurant import DishOut, MenuOut, RestaurantOut, SearchRestaurantsOut
from app.services.eta_service import haversine_km, travel_minutes


class RestaurantService:
    def __init__(
        self,
        restaurant_repo: RestaurantRepository,
        guardrails: GuardrailEngine | None = None,
    ) -> None:
        self._repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()

    async def search_restaurants(
        self,
        user: UserContext,
        *,
        query: str | None = None,
        cuisine: str | None = None,
        diet: str | None = None,
        max_price: int | None = None,
        min_rating: float | None = None,
        max_eta_mins: int | None = None,
        min_spice: int | None = None,
        sort_by: str = "eta",
        limit: int = 8,
    ) -> SearchRestaurantsOut:
        applied_diet = effective_diet(user.diet, diet)
        bounded_limit = max(1, min(limit, 30))

        restaurants = await self._repo.search_open_restaurants(
            city=user.city,
            query=query,
            cuisine=cuisine,
            min_rating=min_rating,
        )
        rest_ids = [r["id"] for r in restaurants]
        dishes = await self._repo.get_dishes_for_restaurants(rest_ids)

        dishes_by_rest: dict[str, list[dict]] = {}
        for d in dishes:
            dishes_by_rest.setdefault(d["restaurant_id"], []).append(d)

        results: list[RestaurantOut] = []
        q_lower = query.strip().lower() if query else None

        for r in restaurants:
            dist_km = haversine_km(user.lat, user.lng, float(r["lat"]), float(r["lng"]))
            t_mins = travel_minutes(dist_km)
            clean_desc, inj_count = sanitize_catalog_text_with_count(r.get("description") or "")
            was_sanitized = inj_count > 0

            safe_matching: list[dict] = []
            for d in dishes_by_rest.get(r["id"], []):
                violation = self._guardrails.check_dish_allowed(
                    user_diet=applied_diet,
                    user_allergens=user.allergens,
                    dish_id=d["id"],
                    dish_name=d["name"],
                    dish_veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    dish_allergens=list(d.get("allergens") or []),
                )
                if violation is not None:
                    continue
                if max_price is not None and int(d["price"]) > max_price:
                    continue
                if min_spice is not None and int(d["spice_level"]) < min_spice:
                    continue
                dish_eta = int(d["prep_minutes"]) + t_mins
                if max_eta_mins is not None and dish_eta > max_eta_mins:
                    continue
                if q_lower and (
                    q_lower not in r["name"].lower()
                    and q_lower not in r["cuisine"].lower()
                    and q_lower not in d["name"].lower()
                ):
                    continue
                safe_matching.append(d)

            if not safe_matching:
                continue

            min_prep = min(int(d["prep_minutes"]) for d in safe_matching)
            min_price = min(int(d["price"]) for d in safe_matching)
            results.append(
                RestaurantOut(
                    id=r["id"],
                    name=r["name"],
                    city=r["city"],
                    cuisine=r["cuisine"],
                    description_sanitized=clean_desc,
                    rating=float(r["rating"]),
                    open_hours=r["open_hours"],
                    is_open=bool(r["is_open"]),
                    price_band=int(r["price_band"]),
                    eta_mins=min_prep + t_mins,
                    matching_safe_dishes_count=len(safe_matching),
                    min_safe_dish_price=min_price,
                    injection_sanitized=was_sanitized,
                )
            )

        if sort_by == "rating":
            results.sort(key=lambda x: (-x.rating, x.eta_mins, x.id))
        elif sort_by == "price":
            results.sort(key=lambda x: (x.min_safe_dish_price or 999999, x.eta_mins, x.id))
        else:
            results.sort(key=lambda x: (x.eta_mins, -x.rating, x.id))

        trimmed = results[:bounded_limit]
        return SearchRestaurantsOut(
            city=user.city,
            count=len(trimmed),
            applied_guardrails={
                "diet": applied_diet,
                "allergens": user.allergens,
                "only_open": True,
            },
            restaurants=trimmed,
        )

    async def get_menu(
        self,
        user: UserContext,
        *,
        restaurant_id: str,
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        search_term: str | None = None,
        include_blocked: bool = False,
    ) -> MenuOut:
        rest = await self._repo.get_restaurant(restaurant_id)
        if not rest:
            raise DomainError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{restaurant_id}' not found.",
                status_code=404,
            )

        dist_km = haversine_km(user.lat, user.lng, float(rest["lat"]), float(rest["lng"]))
        t_mins = travel_minutes(dist_km)
        clean_desc, inj_count = sanitize_catalog_text_with_count(rest.get("description") or "")
        was_sanitized = inj_count > 0

        dishes = await self._repo.get_menu_dishes(
            restaurant_id=restaurant_id,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            search_term=search_term,
        )

        best_safe: dict[tuple[str, int], DishOut] = {}
        best_blocked: dict[tuple[str, int], DishOut] = {}
        blocked_count = 0
        for d in dishes:
            violation = self._guardrails.check_dish_allowed(
                user_diet=user.diet,
                user_allergens=user.allergens,
                dish_id=d["id"],
                dish_name=d["name"],
                dish_veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                dish_allergens=list(d.get("allergens") or []),
            )
            dish_out = DishOut(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens=list(d.get("allergens") or []),
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
                eta_mins=int(d["prep_minutes"]) + t_mins,
                blocked_reason=violation.message if violation else None,
            )
            # Deduplicate exact identical (name, price) pairs, keeping highest-rated dish_id.
            dedup_key = (dish_out.name.strip().lower(), dish_out.price)
            rank = (dish_out.rating, -dish_out.prep_minutes, dish_out.id)
            if violation is not None:
                blocked_count += 1
                if include_blocked:
                    existing = best_blocked.get(dedup_key)
                    if existing is None or rank > (existing.rating, -existing.prep_minutes, existing.id):
                        best_blocked[dedup_key] = dish_out
            else:
                existing = best_safe.get(dedup_key)
                if existing is None or rank > (existing.rating, -existing.prep_minutes, existing.id):
                    best_safe[dedup_key] = dish_out

        safe_dishes = sorted(
            best_safe.values(),
            key=lambda x: (-x.rating, x.price, x.id),
        )
        if include_blocked:
            safe_dishes.extend(
                sorted(best_blocked.values(), key=lambda x: (-x.rating, x.price, x.id))
            )

        min_prep = min((d.prep_minutes for d in safe_dishes), default=15)
        rest_out = RestaurantOut(
            id=rest["id"],
            name=rest["name"],
            city=rest["city"],
            cuisine=rest["cuisine"],
            description_sanitized=clean_desc,
            rating=float(rest["rating"]),
            open_hours=rest["open_hours"],
            is_open=bool(rest["is_open"]),
            price_band=int(rest["price_band"]),
            eta_mins=min_prep + t_mins,
            matching_safe_dishes_count=len([d for d in safe_dishes if d.blocked_reason is None]),
            min_safe_dish_price=min((d.price for d in safe_dishes if d.blocked_reason is None), default=None),
            injection_sanitized=was_sanitized,
        )
        return MenuOut(
            restaurant=rest_out,
            safe_dishes=safe_dishes,
            blocked_count=blocked_count,
        )
