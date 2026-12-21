"""Haversine distance, ETA, and integer-rupee delivery fee helpers."""

from __future__ import annotations

import math


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two coordinates in kilometers."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def travel_minutes(distance_km: float) -> int:
    """~30 km/h urban delivery speed with a 3-minute floor."""
    return max(3, math.ceil(distance_km * 2.0))


def delivery_fee_inr(subtotal_inr: int, distance_km: float) -> int:
    """Integer rupee delivery fee: 0 if empty cart, 20 within 4km, else 35."""
    if subtotal_inr <= 0:
        return 0
    return 20 if distance_km <= 4.0 else 35
