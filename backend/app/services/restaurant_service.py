"""Shared restaurant and menu service used identically by REST and MCP."""

from __future__ import annotations

import re
from typing import Any

from app.core.exceptions import DomainError
from app.guardrails.allergens import check_allergens, normalize_allergens
from app.guardrails.diet import effective_diet
from app.guardrails.engine import GuardrailEngine
from app.guardrails.injection import sanitize_catalog_text_with_count
from app.repositories.restaurant_repo import (
    RestaurantRepository,
    is_restaurant_name_match,
    normalize_food_query,
)
from app.schemas.auth import UserContext
from app.schemas.restaurant import DishOut, MenuOut, RestaurantOut, SearchRestaurantsOut
from app.services.eta_service import haversine_km, travel_minutes

_QUERY_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "near",
        "food",
        "dish",
        "dishes",
        "meal",
        "order",
        "under",
        "please",
        "something",
        "want",
        "office",
    }
)


_NON_CUISINE_TERMS = frozenset(
    {
        "veg",
        "vegetarian",
        "jain",
        "nonveg",
        "non-veg",
        "non veg",
        "eggetarian",
        "vegan",
        "gluten-free",
        "gluten free",
        "dairy-free",
        "dairy free",
        "nut-free",
        "nut free",
        "spicy",
    }
)
_CUISINE_ALIASES: dict[str, str] = {
    "healthy food": "Healthy",
}
_VALID_DIET_FILTERS = frozenset({"veg", "jain", "eggetarian", "nonveg"})


def _is_restaurant_name_query(query: str) -> bool:
    """Return True if `query` looks like a specific restaurant name/ID (e.g. 'Spice House 7', 'R007')."""
    q_clean = query.strip()
    if not q_clean:
        return False
    if re.fullmatch(r"r\d+", q_clean, re.IGNORECASE):
        return True
    if any(ch.isdigit() for ch in q_clean):
        if re.fullmatch(r"\d+\s+[a-z\s]+", q_clean, re.IGNORECASE):
            return False
        return True
    return False


def _sanitize_cuisine_and_diet(
    cuisine: str | None,
    diet: str | None,
) -> tuple[str | None, str | None]:
    """Strip dietary/allergen words mistakenly passed as `cuisine` and ignore non-diet `diet` values."""
    clean_diet: str | None = None
    if diet and diet.strip():
        d_key = diet.strip().lower()
        if d_key in _VALID_DIET_FILTERS:
            clean_diet = d_key

    clean_cuisine: str | None = None
    if cuisine and cuisine.strip():
        raw_c = cuisine.strip()
        c_key = re.sub(r"\s+", " ", raw_c.lower())
        if c_key in _CUISINE_ALIASES:
            clean_cuisine = _CUISINE_ALIASES[c_key]
        elif c_key in _NON_CUISINE_TERMS:
            if c_key in ("veg", "vegetarian") and clean_diet is None:
                clean_diet = "veg"
            elif c_key == "jain" and clean_diet is None:
                clean_diet = "jain"
            elif c_key == "eggetarian" and clean_diet is None:
                clean_diet = "eggetarian"
            clean_cuisine = None
        else:
            clean_cuisine = raw_c

    return clean_cuisine, clean_diet


_NONVEG_QUERY_RE = re.compile(
    r"\b(chicken|mutton|lamb|beef|pork|fish|salmon|tuna|prawn|prawns|shrimp|crab|lobster|seafood|keema|bacon|ham|turkey|duck|meat|nonveg|non-veg)\b",
    re.IGNORECASE,
)
_EGG_QUERY_RE = re.compile(
    r"\b(egg|eggs|omelette|omelet|anda|eggroll)\b",
    re.IGNORECASE,
)


def _detect_query_conflicts(
    query: str,
    *,
    applied_diet: str,
    user_allergens: list[str],
) -> tuple[list[str], list[str]]:
    """Detect explicit allergen or diet conflicts in a raw dish query BEFORE token fallback."""
    blocked_allergens: list[str] = []
    blocked_diets: list[str] = []

    for alg in normalize_allergens(user_allergens):
        av = check_allergens([alg], [], dish_id="", dish_name=query)
        if av is not None and alg not in blocked_allergens:
            blocked_allergens.append(alg)

    diet_low = applied_diet.strip().lower()
    if diet_low in ("veg", "jain"):
        if _NONVEG_QUERY_RE.search(query) or _EGG_QUERY_RE.search(query):
            blocked_diets.append(diet_low)

    return blocked_allergens, blocked_diets


def _query_tokens(query: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", normalize_food_query(query).lower())
    seen: set[str] = set()
    cleaned: list[str] = []
    for tok in tokens:
        if len(tok) < 3 or tok in _QUERY_STOPWORDS:
            continue
        # Basic singular normalization for plural food words (e.g. biryanis -> biryani)
        if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        if tok not in seen:
            seen.add(tok)
            cleaned.append(tok)
    return cleaned


class RestaurantService:
    def __init__(
        self,
        restaurant_repo: RestaurantRepository,
        guardrails: GuardrailEngine | None = None,
    ) -> None:
        self._repo = restaurant_repo
        self._guardrails = guardrails or GuardrailEngine()

    async def _run_search_pass(
        self,
        user: UserContext,
        *,
        applied_diet: str,
        query: str | None,
        cuisine: str | None,
        max_price: int | None,
        min_rating: float | None,
        max_eta_mins: int | None,
        min_spice: int | None,
    ) -> list[RestaurantOut]:
        norm_query = normalize_food_query(query) if (query and query.strip()) else None
        restaurants = await self._repo.search_open_restaurants(
            city=user.city,
            query=norm_query,
            cuisine=cuisine,
            min_rating=min_rating,
        )
        rest_ids = [r["id"] for r in restaurants]
        dishes = await self._repo.get_dishes_for_restaurants(rest_ids)

        dishes_by_rest: dict[str, list[dict]] = {}
        for d in dishes:
            dishes_by_rest.setdefault(d["restaurant_id"], []).append(d)

        results: list[RestaurantOut] = []
        q_lower = norm_query.lower() if norm_query else None

        for r in restaurants:
            dist_km = haversine_km(user.lat, user.lng, float(r["lat"]), float(r["lng"]))
            t_mins = travel_minutes(dist_km)
            clean_desc, inj_count = sanitize_catalog_text_with_count(r.get("description") or "")
            was_sanitized = inj_count > 0

            name_lookup_hit = bool(
                norm_query and is_restaurant_name_match(norm_query, r["id"], r["name"])
            )
            cuisine_hit = bool(q_lower and q_lower == r["cuisine"].lower())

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
                # Match ONLY actual dish names, exact cuisine, or explicit restaurant-name lookups
                # (never single-word dish queries like "biryani" against "Biryani Express 93").
                if (
                    q_lower
                    and not name_lookup_hit
                    and not cuisine_hit
                    and q_lower not in d["name"].lower()
                ):
                    continue
                safe_matching.append(d)

            if not safe_matching:
                continue

            min_prep = min(int(d["prep_minutes"]) for d in safe_matching)
            min_price = min(int(d["price"]) for d in safe_matching)
            ranked_safe = sorted(
                safe_matching,
                key=lambda d: (-float(d["rating"]), int(d["price"]), str(d["id"])),
            )
            sample_dishes: list[dict[str, Any]] = []
            seen_sample_names: set[str] = set()
            for d in ranked_safe:
                if d["name"] in seen_sample_names:
                    continue
                seen_sample_names.add(d["name"])
                sample_dishes.append(
                    {
                        "id": d["id"],
                        "name": d["name"],
                        "price": int(d["price"]),
                        "spice_level": int(d["spice_level"]),
                        "jain_friendly": bool(d["jain_friendly"]),
                    }
                )
                if len(sample_dishes) >= 3:
                    break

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
                    sample_dishes=sample_dishes,
                    injection_sanitized=was_sanitized,
                )
            )
        return results

    async def _inspect_blocked_matches(
        self,
        user: UserContext,
        *,
        applied_diet: str,
        query: str | None = None,
        cuisine: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Check whether `query`/`cuisine` matched dishes in `user.city` that were blocked by guardrails."""
        norm_query = normalize_food_query(query) if (query and query.strip()) else None
        restaurants = await self._repo.search_open_restaurants(
            city=user.city,
            query=norm_query,
            cuisine=cuisine,
        )
        if not restaurants:
            return [], []
        dishes = await self._repo.get_dishes_for_restaurants([r["id"] for r in restaurants])
        rest_by_id = {r["id"]: r for r in restaurants}
        q_lower = norm_query.lower() if norm_query else None
        c_lower = cuisine.strip().lower() if (cuisine and cuisine.strip()) else None

        blocked_allergens: list[str] = []
        blocked_diets: list[str] = []
        for d in dishes:
            r = rest_by_id.get(d["restaurant_id"])
            if not r:
                continue
            if c_lower and r["cuisine"].lower() != c_lower:
                continue
            if q_lower and norm_query and (
                q_lower not in d["name"].lower()
                and q_lower != r["cuisine"].lower()
                and not is_restaurant_name_match(norm_query, r["id"], r["name"])
            ):
                continue
            v = self._guardrails.check_dish_allowed(
                user_diet=applied_diet,
                user_allergens=user.allergens,
                dish_id=d["id"],
                dish_name=d["name"],
                dish_veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                dish_allergens=list(d.get("allergens") or []),
            )
            if v is not None:
                if v.code == "GUARDRAIL_ALLERGEN_CONFLICT":
                    alg = str(v.details.get("allergen") or "")
                    if alg and alg not in blocked_allergens:
                        blocked_allergens.append(alg)
                elif v.code == "GUARDRAIL_DIET_VIOLATION":
                    ud = str(v.details.get("user_diet") or applied_diet)
                    if ud and ud not in blocked_diets:
                        blocked_diets.append(ud)
        return blocked_allergens, blocked_diets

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
        cuisine, sanitized_diet = _sanitize_cuisine_and_diet(cuisine, diet)
        applied_diet = effective_diet(user.diet, sanitized_diet)
        bounded_limit = max(1, min(limit, 30))

        results = await self._run_search_pass(
            user,
            applied_diet=applied_diet,
            query=query,
            cuisine=cuisine,
            max_price=max_price,
            min_rating=min_rating,
            max_eta_mins=max_eta_mins,
            min_spice=min_spice,
        )

        blocked_by_allergens: list[str] = []
        blocked_by_diet: list[str] = []
        blocked_reason: str | None = None
        unavailable_reason: str | None = None
        available_cuisines_in_city: list[str] = []
        fallback_note: str | None = None
        hint: str | None = None

        if not results and cuisine and cuisine.strip():
            available = await self._repo.get_open_cuisines_in_city(user.city)
            c_lower = cuisine.strip().lower()
            has_cuisine_in_city = any(c_lower == c.lower() for c in available)
            if not has_cuisine_in_city:
                available_cuisines_in_city = available
                cuisines_label = ", ".join(available) if available else "none currently open"
                allergen_labels = [a.replace("_", " ") for a in (user.allergens or [])]
                allergen_free = ", ".join(f"{a}-free" for a in allergen_labels)
                unavailable_reason = (
                    f"There are currently no open {cuisine.strip()} restaurants in {user.city} "
                    f"(this is not due to your dietary restrictions). "
                    f"Available open cuisines in {user.city}: {cuisines_label}."
                    + (
                        f" You can offer {allergen_free} safe alternatives in {user.city}."
                        if allergen_free
                        else ""
                    )
                )
                hint = (
                    f"Tell the user honestly that {cuisine.strip()} is not currently available in {user.city} "
                    f"(do not blame diet/allergens and NEVER substitute unrelated cuisines as {cuisine.strip()})"
                    + (
                        f", explicitly acknowledge their {', '.join(allergen_labels)} allergy "
                        f"(e.g. 'Sorry, there are currently no open {cuisine.strip()} restaurants in {user.city}. "
                        f"Here are {allergen_free} safe alternatives in {user.city}:'), "
                        f"and call search_restaurants(cuisine=None, query=None) once to show 3–4 safe restaurants."
                        if allergen_free
                        else f", and offer safe alternatives from the available cuisines: {cuisines_label}."
                    )
                )

        if not results and not unavailable_reason and ((query and query.strip()) or (cuisine and cuisine.strip())):
            q_stripped = query.strip() if (query and query.strip()) else None
            is_name_query = bool(q_stripped and _is_restaurant_name_query(q_stripped))
            blocked_by_allergens, blocked_by_diet = await self._inspect_blocked_matches(
                user,
                applied_diet=applied_diet,
                query=q_stripped,
                cuisine=cuisine,
            )
            if q_stripped and not is_name_query:
                q_allergens, q_diets = _detect_query_conflicts(
                    q_stripped,
                    applied_diet=applied_diet,
                    user_allergens=user.allergens,
                )
                for alg in q_allergens:
                    if alg not in blocked_by_allergens:
                        blocked_by_allergens.append(alg)
                for d_name in q_diets:
                    if d_name not in blocked_by_diet:
                        blocked_by_diet.append(d_name)
            label = q_stripped or (cuisine.strip() if cuisine else "")
            if blocked_by_allergens or blocked_by_diet:
                parts: list[str] = []
                if blocked_by_allergens:
                    parts.append(f"restricted allergen(s): {', '.join(blocked_by_allergens)}")
                if blocked_by_diet:
                    parts.append(f"diet restriction: {', '.join(blocked_by_diet)}")
                blocked_reason = (
                    f"All matching dishes for '{label}' conflict with your "
                    f"{' and '.join(parts)}."
                )
                hint = (
                    "Refuse the unsafe dish clearly naming the conflicting allergen/diet, "
                    "and call search_restaurants(query=None) to suggest 3 safe alternatives."
                )
            elif q_stripped:
                tokens = [] if is_name_query else _query_tokens(q_stripped)
                if len(tokens) >= 2:
                    merged: dict[str, RestaurantOut] = {}
                    matched_tokens: list[str] = []
                    for tok in tokens:
                        tok_results = await self._run_search_pass(
                            user,
                            applied_diet=applied_diet,
                            query=tok,
                            cuisine=cuisine,
                            max_price=max_price,
                            min_rating=min_rating,
                            max_eta_mins=max_eta_mins,
                            min_spice=min_spice,
                        )
                        if tok_results:
                            matched_tokens.append(tok)
                            for r in tok_results:
                                existing = merged.get(r.id)
                                if existing is None or r.matching_safe_dishes_count > existing.matching_safe_dishes_count:
                                    merged[r.id] = r
                    if merged:
                        results = list(merged.values())
                        fallback_note = (
                            f"No exact match for '{q_stripped}' in {user.city}; "
                            f"showing safe restaurants matching '{', '.join(matched_tokens)}'."
                        )
                        hint = (
                            f"No exact dish matches '{q_stripped}'; the closest safe matches are already in sample_dishes. "
                            "Pick the best match directly or inspect at most 1 restaurant — do NOT loop get_menu across multiple restaurants. "
                            "If the user requested a bulk quantity whose estimated total exceeds ₹2,000, explicitly mention the estimated total "
                            "and warn about the ₹2,000 high-value threshold."
                        )
                if not results:
                    available = await self._repo.get_open_cuisines_in_city(user.city)
                    available_cuisines_in_city = available
                    cuisines_label = ", ".join(available) if available else "none currently open"
                    if is_name_query:
                        unavailable_reason = (
                            f"No open restaurant matching '{q_stripped}' was found in {user.city}. "
                            f"Available open cuisines in {user.city}: {cuisines_label}."
                        )
                        hint = (
                            f"Tell the user honestly that no open restaurant matching '{q_stripped}' "
                            f"was found in {user.city}, and offer the exact available cuisines: {cuisines_label}."
                        )
                    else:
                        unavailable_reason = (
                            f"No open restaurants in {user.city} currently serve '{q_stripped}' on their menu "
                            f"(note: synthetic restaurant names may not reflect their actual cuisine or menu). "
                            f"Available open cuisines in {user.city}: {cuisines_label}."
                        )
                        hint = (
                            f"Tell the user honestly that no open restaurant in {user.city} currently serves "
                            f"'{q_stripped}' on its menu. NEVER claim a restaurant serves a dish just because "
                            "the word appears in its restaurant name, NEVER silently substitute another dish, "
                            f"and offer the exact available cuisines: {cuisines_label}."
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
            blocked_by_allergens=blocked_by_allergens,
            blocked_by_diet=blocked_by_diet,
            blocked_reason=blocked_reason,
            unavailable_reason=unavailable_reason,
            available_cuisines_in_city=available_cuisines_in_city,
            fallback_note=fallback_note,
            hint=hint,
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
        query: str | None = None,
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

        raw_search = query.strip() if (query and query.strip()) else search_term
        effective_search = normalize_food_query(raw_search) if raw_search else None
        dishes = await self._repo.get_menu_dishes(
            restaurant_id=restaurant_id,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            search_term=effective_search,
        )

        def _partition_dishes(raw_dishes: list[dict[str, Any]]) -> tuple[dict[tuple[str, int], DishOut], dict[tuple[str, int], DishOut], int]:
            b_safe: dict[tuple[str, int], DishOut] = {}
            b_blocked: dict[tuple[str, int], DishOut] = {}
            b_count = 0
            for d in raw_dishes:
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
                dedup_key = (dish_out.name.strip().lower(), dish_out.price)
                rank = (dish_out.rating, -dish_out.prep_minutes, dish_out.id)
                if violation is not None:
                    b_count += 1
                    if include_blocked:
                        existing = b_blocked.get(dedup_key)
                        if existing is None or rank > (existing.rating, -existing.prep_minutes, existing.id):
                            b_blocked[dedup_key] = dish_out
                else:
                    existing = b_safe.get(dedup_key)
                    if existing is None or rank > (existing.rating, -existing.prep_minutes, existing.id):
                        b_safe[dedup_key] = dish_out
            return b_safe, b_blocked, b_count

        best_safe, best_blocked, blocked_count = _partition_dishes(dishes)
        fallback_note: str | None = None

        if not bool(rest["is_open"]):
            # Do not return orderable dishes from a closed restaurant so the LLM never
            # offers "available options" while the restaurant is closed.
            best_safe = {}
            best_blocked = {}
            fallback_note = (
                f"CLOSED: {rest['name']} ({rest['id']}) is currently closed "
                f"(open hours: {rest['open_hours']}) and NO dishes from this restaurant can be ordered. "
                "Inform the user clearly that this restaurant is closed/unavailable "
                "and do NOT list available options or offer to add dishes from it to the cart."
            )
        elif not best_safe and effective_search:
            tokens = _query_tokens(effective_search)
            if len(tokens) >= 2:
                all_dishes = await self._repo.get_menu_dishes(
                    restaurant_id=restaurant_id,
                    max_price=max_price,
                    min_spice=min_spice,
                    max_spice=max_spice,
                    search_term=None,
                )
                matched_dishes = [
                    d for d in all_dishes if any(tok in d["name"].lower() for tok in tokens)
                ]
                fb_safe, fb_blocked, fb_blocked_count = _partition_dishes(matched_dishes)
                if fb_safe:
                    matched_tokens = [
                        tok
                        for tok in tokens
                        if any(tok in d.name.lower() for d in fb_safe.values())
                    ]
                    best_safe = fb_safe
                    best_blocked = fb_blocked
                    blocked_count = fb_blocked_count
                    fallback_note = (
                        f"No exact match for '{raw_search.strip()}' at this restaurant; "
                        f"showing safe dishes matching '{', '.join(matched_tokens)}'."
                    )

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
            fallback_note=fallback_note,
        )
