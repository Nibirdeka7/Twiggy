"""FastAPI dependencies wiring repositories, services, and authenticated CurrentUser."""

from __future__ import annotations

from fastapi import Depends, Header

from app.core.exceptions import DomainError
from app.db.pool import get_pool
from app.repositories.cart_repo import CartRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import UserContext
from app.services.auth_service import AuthService
from app.services.cart_service import CartService
from app.services.restaurant_service import RestaurantService


def get_user_repo() -> UserRepository:
    return UserRepository(get_pool())


def get_restaurant_repo() -> RestaurantRepository:
    return RestaurantRepository(get_pool())


def get_cart_repo() -> CartRepository:
    return CartRepository(get_pool())


def get_auth_service(user_repo: UserRepository = Depends(get_user_repo)) -> AuthService:
    return AuthService(user_repo)


def get_restaurant_service(
    restaurant_repo: RestaurantRepository = Depends(get_restaurant_repo),
) -> RestaurantService:
    return RestaurantService(restaurant_repo)


def get_cart_service(
    cart_repo: CartRepository = Depends(get_cart_repo),
    restaurant_repo: RestaurantRepository = Depends(get_restaurant_repo),
) -> CartService:
    return CartService(cart_repo, restaurant_repo)


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise DomainError("UNAUTHORIZED", "Missing Authorization header.", status_code=401)
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise DomainError(
            "UNAUTHORIZED",
            "Authorization header must use Bearer token format.",
            status_code=401,
        )
    return parts[1].strip()


async def get_current_user(
    authorization: str | None = Header(default=None),
    auth_service: AuthService = Depends(get_auth_service),
) -> UserContext:
    raw_token = extract_bearer_token(authorization)
    return await auth_service.resolve_bearer_token(raw_token)


async def get_bearer_token(
    authorization: str | None = Header(default=None),
) -> str:
    return extract_bearer_token(authorization)
