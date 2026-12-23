"""Group order endpoints (host session management + public Incognito-ready friend endpoints)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_current_user, get_group_service
from app.core.config import get_settings
from app.schemas.auth import UserContext
from app.schemas.group import (
    AddGroupItemRequest,
    GroupMenuOut,
    GroupSessionHostOut,
    GroupSessionPublicOut,
    JoinGroupRequest,
    PatchGroupItemRequest,
)
from app.services.group_service import GroupService

router = APIRouter(prefix="/api/group-sessions", tags=["group-orders"])


@router.post("", response_model=GroupSessionHostOut)
async def create_group_session(
    request: Request,
    user: UserContext = Depends(get_current_user),
    group_service: GroupService = Depends(get_group_service),
) -> GroupSessionHostOut:
    origin = request.headers.get("origin") or (
        get_settings().cors_origin_list[0]
        if get_settings().cors_origin_list
        else "http://localhost:5173"
    )
    return await group_service.create_or_get_session(user, share_origin=origin)


@router.get("/{code}", response_model=GroupSessionPublicOut)
async def get_group_session(
    code: str,
    group_service: GroupService = Depends(get_group_service),
) -> GroupSessionPublicOut:
    return await group_service.get_public_session(code)


@router.get("/{code}/menu/{restaurant_id}", response_model=GroupMenuOut)
async def get_group_restaurant_menu(
    code: str,
    restaurant_id: str,
    participant_name: str | None = None,
    include_blocked: bool = True,
    group_service: GroupService = Depends(get_group_service),
) -> GroupMenuOut:
    return await group_service.get_public_menu(
        code,
        restaurant_id,
        participant_name=participant_name,
        include_blocked=include_blocked,
    )


@router.post("/{code}/join", response_model=GroupSessionPublicOut)
async def join_group_session(
    code: str,
    body: JoinGroupRequest,
    group_service: GroupService = Depends(get_group_service),
) -> GroupSessionPublicOut:
    return await group_service.join_session(code, body)


@router.post("/{code}/items", response_model=GroupSessionPublicOut)
async def add_group_cart_item(
    code: str,
    body: AddGroupItemRequest,
    group_service: GroupService = Depends(get_group_service),
) -> GroupSessionPublicOut:
    return await group_service.add_group_item(code, body)


@router.patch("/{code}/items/{item_id}", response_model=GroupSessionPublicOut)
async def patch_group_cart_item(
    code: str,
    item_id: str,
    body: PatchGroupItemRequest,
    group_service: GroupService = Depends(get_group_service),
) -> GroupSessionPublicOut:
    return await group_service.update_group_item(code, item_id, body)


@router.delete("/{code}")
async def close_group_session(
    code: str,
    user: UserContext = Depends(get_current_user),
    group_service: GroupService = Depends(get_group_service),
) -> dict:
    return await group_service.close_session(user, code)
