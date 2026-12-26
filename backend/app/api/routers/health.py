"""Health check router."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_user_repo
from app.repositories.user_repo import UserRepository

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(user_repo: UserRepository = Depends(get_user_repo)) -> dict[str, object]:
    count = await user_repo.count_restaurants()
    return {
        "status": "ok",
        "db": "up",
        "restaurants_seeded": count,
    }
@router.get("/ping")
async def ping() -> dict[str, str]:
        return {"status": "ok"}
    
