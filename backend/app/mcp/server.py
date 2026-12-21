"""MCPServer (mcp v2) stateless Streamable HTTP server exposing the 4 v0.1 commerce tools."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.core.exceptions import DomainError
from app.db.pool import get_pool
from app.guardrails.injection import wrap_untrusted_catalog_data
from app.mcp.auth import MCPAuthMiddleware, get_mcp_user
from app.repositories.cart_repo import CartRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.services.cart_service import CartService
from app.services.restaurant_service import RestaurantService

mcp = MCPServer("twiggy-genie")


def _restaurant_service() -> RestaurantService:
    return RestaurantService(RestaurantRepository(get_pool()))


def _cart_service() -> CartService:
    pool = get_pool()
    return CartService(CartRepository(pool), RestaurantRepository(pool))


def _raise_tool_error(exc: DomainError) -> None:
    raise ToolError(json.dumps(exc.to_dict()))


@mcp.tool()
async def search_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_mins: int | None = None,
    min_spice: int | None = None,
    sort_by: str = "eta",
    limit: int = 8,
) -> dict[str, Any]:
    """Search open restaurants in the authenticated user's city with safe matching dishes."""
    user = get_mcp_user()
    result = await _restaurant_service().search_restaurants(
        user,
        query=query,
        cuisine=cuisine,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_mins=max_eta_mins,
        min_spice=min_spice,
        sort_by=sort_by,
        limit=limit,
    )
    payload = result.model_dump()
    for r in payload["restaurants"]:
        r["description_sanitized"] = wrap_untrusted_catalog_data(r["description_sanitized"])
    return payload


@mcp.tool()
async def get_menu(
    restaurant_id: str,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    search_term: str | None = None,
    include_blocked: bool = False,
) -> dict[str, Any]:
    """Fetch a restaurant's menu filtered by the user's diet and allergens. Always use dish.id."""
    user = get_mcp_user()
    try:
        result = await _restaurant_service().get_menu(
            user,
            restaurant_id=restaurant_id,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            search_term=search_term,
            include_blocked=include_blocked,
        )
    except DomainError as exc:
        _raise_tool_error(exc)
    payload = result.model_dump()
    payload["restaurant"]["description_sanitized"] = wrap_untrusted_catalog_data(
        payload["restaurant"]["description_sanitized"]
    )
    return payload


@mcp.tool()
async def add_to_cart(
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
    mode: str = "increment",
    clear_other_restaurant: bool = False,
) -> dict[str, Any]:
    """Add, update, or remove (quantity=0, mode='set') a dish in the authenticated user's cart."""
    user = get_mcp_user()
    try:
        cart = await _cart_service().add_to_cart(
            user,
            restaurant_id=restaurant_id,
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            clear_other_restaurant=clear_other_restaurant,
        )
    except DomainError as exc:
        _raise_tool_error(exc)
    return {"status": "UPDATED", "cart": cart.model_dump()}


@mcp.tool()
async def view_cart() -> dict[str, Any]:
    """View the authenticated user's live cart, subtotal, delivery fee, total, and ETA."""
    user = get_mcp_user()
    cart = await _cart_service().view_cart(user)
    return cart.model_dump()


def create_mcp_asgi_app() -> MCPAuthMiddleware:
    """Return the Streamable HTTP MCP ASGI app wrapped with Bearer auth middleware."""
    return MCPAuthMiddleware(
        mcp.streamable_http_app(stateless_http=True, json_response=True)
    )
