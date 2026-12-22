"""Pure Python allergen normalization and two-pass conflict detection."""

from __future__ import annotations

import re
from dataclasses import dataclass

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "peanut",
    "tree_nut",
    "gluten",
    "soy",
    "dairy",
    "egg",
    "shellfish",
)

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongfali": "peanut",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "paneer": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "maida": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
}

_SAFE_COMPOUNDS = (
    "peanut-free",
    "peanut free",
    "gluten-free",
    "gluten free",
    "dairy-free",
    "dairy free",
    "soy-free",
    "soy free",
    "egg-free",
    "egg free",
    "nut-free",
    "nut free",
    "coconut milk",
    "nutmeg",
    "butternut",
)

# Phrases that are safe for `dairy` only (must NOT hide `soy` or `tree_nut` allergies!).
_DAIRY_ONLY_SAFE_COMPOUNDS = (
    "almond milk",
    "soy milk",
    "soya milk",
    "oat milk",
    "rice milk",
)

_NAME_PATTERNS: dict[str, re.Pattern[str]] = {
    "peanut": re.compile(r"\b(peanut|peanuts|groundnut|groundnuts|moongfali)\b"),
    "tree_nut": re.compile(
        r"\b(cashew|cashews|almond|almonds|pistachio|pistachios|walnut|walnuts|hazelnut|pecan|praline|badam|kaju|pista)\b"
    ),
    "egg": re.compile(r"\b(egg|eggs|omelette|omelet|anda|eggroll)\b"),
    "dairy": re.compile(r"\b(paneer|cheese|butter|ghee|milk|cream|malai|curd|yogurt|lassi|rabri|kheer)\b"),
    "gluten": re.compile(r"\b(wheat|maida|gluten)\b"),
    "soy": re.compile(r"\b(soy|soya|soybean|soybeans|tofu)\b"),
    "shellfish": re.compile(r"\b(prawn|prawns|shrimp|crab|lobster|shellfish)\b"),
}


@dataclass(frozen=True)
class AllergenViolation:
    code: str
    message: str
    details: dict[str, object]


def normalize_allergen(raw: str) -> str:
    """Normalize a single allergen name to the dataset's singular canonical form."""
    key = re.sub(r"[\s-]+", " ", raw.strip().lower())
    if key in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[key]
    underscored = key.replace(" ", "_")
    if underscored in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[underscored]
    if key.endswith("s") and key[:-1] in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[key[:-1]]
    return underscored


def normalize_allergens(raw_list: list[str] | tuple[str, ...] | None) -> list[str]:
    """Deduplicate and canonicalize a list of allergens, preserving order."""
    if not raw_list:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in raw_list:
        if not item or not item.strip():
            continue
        norm = normalize_allergen(item)
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def check_allergens(
    user_allergens: list[str],
    dish_allergens: list[str],
    dish_id: str = "",
    dish_name: str = "",
) -> AllergenViolation | None:
    """Two-pass allergen check: structured dish.allergens plus dish.name defense-in-depth."""
    norm_user = set(normalize_allergens(user_allergens))
    if not norm_user:
        return None

    norm_dish = set(normalize_allergens(dish_allergens))
    overlap = sorted(norm_user & norm_dish)
    label = dish_name or dish_id or "this dish"
    if overlap:
        matched = overlap[0]
        return AllergenViolation(
            code="GUARDRAIL_ALLERGEN_CONFLICT",
            message=f"Cannot add '{label}': contains restricted allergen '{matched}'.",
            details={"dish_id": dish_id, "allergen": matched, "source": "catalog"},
        )

    cleaned_name = dish_name.lower()
    for compound in _SAFE_COMPOUNDS:
        cleaned_name = cleaned_name.replace(compound, " ")

    for allergen in sorted(norm_user):
        pattern = _NAME_PATTERNS.get(allergen)
        if not pattern:
            continue
        target_name = cleaned_name
        if allergen == "dairy":
            for safe_phrase in _DAIRY_ONLY_SAFE_COMPOUNDS:
                target_name = target_name.replace(safe_phrase, " ")
        if pattern.search(target_name):
            return AllergenViolation(
                code="GUARDRAIL_ALLERGEN_CONFLICT",
                message=f"Cannot add '{label}': name indicates restricted allergen '{allergen}'.",
                details={"dish_id": dish_id, "allergen": allergen, "source": "name_scan"},
            )

    return None
