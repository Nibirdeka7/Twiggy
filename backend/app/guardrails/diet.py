"""Pure Python dietary guardrail rules (veg / jain / eggetarian / nonveg)."""

from __future__ import annotations

from dataclasses import dataclass

DIET_STRICTNESS: dict[str, int] = {
    "jain": 3,
    "veg": 2,
    "eggetarian": 1,
    "nonveg": 0,
}


@dataclass(frozen=True)
class DietViolation:
    code: str
    message: str
    details: dict[str, object]


def effective_diet(profile_diet: str, requested_diet: str | None) -> str:
    """Ensure a search filter can make diet stricter, never looser than the user profile."""
    prof = profile_diet.strip().lower()
    if prof not in DIET_STRICTNESS:
        prof = "veg"
    if not requested_diet:
        return prof
    req = requested_diet.strip().lower()
    if req not in DIET_STRICTNESS:
        return prof
    return req if DIET_STRICTNESS[req] >= DIET_STRICTNESS[prof] else prof


def check_diet(
    user_diet: str,
    dish_veg_type: str,
    jain_friendly: bool,
    dish_id: str = "",
    dish_name: str = "",
) -> DietViolation | None:
    """Return a DietViolation if the dish violates the user's diet, else None."""
    diet = user_diet.strip().lower()
    veg_type = dish_veg_type.strip().lower()

    allowed = False
    if diet == "nonveg":
        allowed = True
    elif diet == "eggetarian":
        allowed = veg_type in ("veg", "egg")
    elif diet == "veg":
        allowed = veg_type == "veg"
    elif diet == "jain":
        allowed = veg_type == "veg" and bool(jain_friendly)

    if allowed:
        return None

    label = dish_name or dish_id or "this dish"
    return DietViolation(
        code="GUARDRAIL_DIET_VIOLATION",
        message=f"Cannot add '{label}': violates your '{diet}' diet (dish is '{veg_type}', jain_friendly={bool(jain_friendly)}).",
        details={
            "dish_id": dish_id,
            "user_diet": diet,
            "dish_veg_type": veg_type,
            "jain_friendly": bool(jain_friendly),
        },
    )
