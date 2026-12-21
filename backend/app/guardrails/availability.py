"""Pure Python restaurant availability guardrail (is_open flag only, never wall-clock)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AvailabilityViolation:
    code: str
    message: str
    details: dict[str, object]


def check_restaurant_open(
    is_open: bool,
    restaurant_id: str = "",
    restaurant_name: str = "",
) -> AvailabilityViolation | None:
    """Reject closed restaurants strictly based on the dataset is_open boolean."""
    if is_open:
        return None
    label = restaurant_name or restaurant_id or "This restaurant"
    return AvailabilityViolation(
        code="RESTAURANT_CLOSED",
        message=f"'{label}' is currently closed and cannot accept orders.",
        details={"restaurant_id": restaurant_id, "is_open": False},
    )
