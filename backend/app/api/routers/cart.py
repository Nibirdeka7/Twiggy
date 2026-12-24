"""Cart REST endpoints (GET, POST items, PATCH/DELETE item)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_cart_service, get_current_user
from app.schemas.auth import UserContext
from app.schemas.cart import AddCartItemRequest, CartOut, PatchCartItemRequest
from app.services.cart_service import CartService

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
async def view_cart(
    user: UserContext = Depends(get_current_user),
    cart_service: CartService = Depends(get_cart_service),
) -> CartOut:
    return await cart_service.view_cart(user)


@router.post("/items", response_model=CartOut)
async def add_cart_item(
    body: AddCartItemRequest,
    user: UserContext = Depends(get_current_user),
    cart_service: CartService = Depends(get_cart_service),
) -> CartOut:
    return await cart_service.add_to_cart(
        user,
        restaurant_id=body.restaurant_id,
        dish_id=body.dish_id,
        quantity=body.quantity,
        mode=body.mode,
        clear_other_restaurant=body.clear_other_restaurant,
        expected_dish_name=body.expected_dish_name,
    )


@router.patch("/items/{item_id}", response_model=CartOut)
async def patch_cart_item(
    item_id: str,
    body: PatchCartItemRequest,
    user: UserContext = Depends(get_current_user),
    cart_service: CartService = Depends(get_cart_service),
) -> CartOut:
    return await cart_service.update_item_quantity(
        user,
        item_id=item_id,
        quantity=body.quantity,
    )


@router.delete("/items/{item_id}", response_model=CartOut)
async def delete_cart_item(
    item_id: str,
    user: UserContext = Depends(get_current_user),
    cart_service: CartService = Depends(get_cart_service),
) -> CartOut:
    return await cart_service.remove_item(user, item_id=item_id)
