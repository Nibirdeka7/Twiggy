"""Weather and time-of-day recommendation context endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, get_restaurant_repo, get_weather_service
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.services.weather_service import WeatherService

router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])


@router.get("/context")
async def get_recommendation_context(
    user: UserContext = Depends(get_current_user),
    restaurant_repo: RestaurantRepository = Depends(get_restaurant_repo),
    weather_service: WeatherService = Depends(get_weather_service),
) -> dict:
    available = await restaurant_repo.get_open_cuisines_in_city(user.city)
    return await weather_service.get_context(user, available_cuisines=available)
