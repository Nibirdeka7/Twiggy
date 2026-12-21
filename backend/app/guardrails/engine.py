"""GuardrailEngine facade combining availability, diet, and allergen checks."""

from __future__ import annotations

from dataclasses import dataclass

from app.guardrails.allergens import check_allergens
from app.guardrails.availability import check_restaurant_open
from app.guardrails.diet import check_diet


@dataclass(frozen=True)
class GuardrailViolation:
    code: str
    message: str
    details: dict[str, object]


class GuardrailEngine:
    """Pure deterministic safety checks shared by catalog filtering and cart writes."""

    def check_restaurant_is_open(
        self,
        is_open: bool,
        restaurant_id: str = "",
        restaurant_name: str = "",
    ) -> GuardrailViolation | None:
        v = check_restaurant_open(is_open, restaurant_id, restaurant_name)
        return GuardrailViolation(v.code, v.message, v.details) if v else None

    def check_dish_allowed(
        self,
        *,
        user_diet: str,
        user_allergens: list[str],
        dish_id: str,
        dish_name: str,
        dish_veg_type: str,
        jain_friendly: bool,
        dish_allergens: list[str],
    ) -> GuardrailViolation | None:
        diet_v = check_diet(
            user_diet=user_diet,
            dish_veg_type=dish_veg_type,
            jain_friendly=jain_friendly,
            dish_id=dish_id,
            dish_name=dish_name,
        )
        if diet_v is not None:
            return GuardrailViolation(diet_v.code, diet_v.message, diet_v.details)

        allergen_v = check_allergens(
            user_allergens=user_allergens,
            dish_allergens=dish_allergens,
            dish_id=dish_id,
            dish_name=dish_name,
        )
        if allergen_v is not None:
            return GuardrailViolation(allergen_v.code, allergen_v.message, allergen_v.details)

        return None
