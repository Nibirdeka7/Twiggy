"""User profile REST endpoints (GET /api/users/me and PATCH /api/users/me)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import get_auth_service, get_current_user
from app.schemas.auth import ProfilePatchRequest, UserContext
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me")
async def get_me_summary(
    user: UserContext = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    return await auth_service.get_profile_summary(user)


@router.patch("/me", response_model=UserContext)
async def patch_me(
    body: ProfilePatchRequest,
    user: UserContext = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service),
) -> UserContext:
    return await auth_service.update_profile(user, body)
