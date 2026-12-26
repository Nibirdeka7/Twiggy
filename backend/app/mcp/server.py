"""MCPServer (mcp v2) stateless Streamable HTTP server exposing all 8 commerce tools."""

from __future__ import annotations
import os
import json
import logging
import time
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from app.core.exceptions import DomainError
from app.db.pool import get_pool
from app.guardrails.injection import wrap_untrusted_catalog_data
from app.mcp.auth import MCPAuthMiddleware, get_mcp_user
from app.repositories.cart_repo import CartRepository
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.group_repo import GroupRepository
from app.repositories.order_repo import OrderRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.services.cart_service import CartService
from app.services.confirmation_service import ConfirmationService
from app.services.event_bus import get_event_bus
from app.services.order_service import OrderService
from app.services.restaurant_service import RestaurantService

_extra_hosts = [
    h.strip()
    for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",")
    if h.strip()
]

_transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=[
        "twiggy-g27g.onrender.com",
        "twiggy-g27g.onrender.com:*",
        "127.0.0.1:*",
        "localhost:*",
        *_extra_hosts,
    ],
    allowed_origins=[
        "https://twiggy-nibir.vercel.app",
        "http://127.0.0.1:*",
        "http://localhost:*",
    ],
)

perf_logger = logging.getLogger("twiggy.perf")
mcp = MCPServer("twiggy-genie")


def _restaurant_service() -> RestaurantService:
    return RestaurantService(RestaurantRepository(get_pool()))


def _cart_service() -> CartService:
    pool = get_pool()
    return CartService(
        CartRepository(pool),
        RestaurantRepository(pool),
        confirmation_repo=ConfirmationRepository(pool),
    )


def _confirmation_service() -> ConfirmationService:
    pool = get_pool()
    return ConfirmationService(
        ConfirmationRepository(pool),
        _cart_service(),
        RestaurantRepository(pool),
        group_repo=GroupRepository(pool),
    )


def _order_service() -> OrderService:
    pool = get_pool()
    return OrderService(
        OrderRepository(pool),
        event_bus=get_event_bus(),
        restaurant_repo=RestaurantRepository(pool),
    )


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
    """Search open restaurants in the user's city with safe matching dishes.

    Mapping guidance:
    - Valid `cuisine` values (ONLY these 8): 'Biryani', 'Chinese', 'Desserts', 'Healthy', 'North Indian', 'Seafood', 'South Indian', 'Street Food'.
    - When searching for a specific dish name (like 'paneer biryani'), set `query='paneer biryani'` and leave `cuisine=None` so dishes aren't missed due to cuisine mismatch.
    - NEVER pass 'Vegetarian', 'Veg', 'Jain', or 'Non-Veg' as `cuisine` (diet and allergens are enforced automatically from the user's profile, or use `diet`).
    - NEVER invent optional filter arguments (`min_spice`, `cuisine`, `max_eta_mins`, `min_rating`).
      Only pass `min_spice` when the user EXPLICITLY asks for spicy/teekha/masaledar/mirchi/chatpata food;
      otherwise leave `min_spice=None`.
    - Do NOT pass mood/taste words like 'chatpata', 'masaledar', 'teekha', 'spicy',
      'tangy', or 'tasty' into `query` (it only does text matching on names/dishes).
    - Map explicit Hinglish/mood terms and dessert queries to structured filters instead:
      * 'chatpata'/'tangy' -> min_spice=2 (optionally cuisine='Street Food' if snacks/chaat asked, else leave cuisine unset)
      * 'masaledar'/'teekha'/'spicy'/'mirchi' -> min_spice=3 (leave cuisine unset unless explicitly requested)
      * 'fast food'/'snacks'/'chaat' -> cuisine='Street Food'
      * 'sweet'/'sweets'/'dessert'/'desserts'/'meetha'/'mithai'/'ice cream'/'cake'/'brownie'/'kuch meetha' -> cuisine='Desserts' with query=None (unless searching a specific dish name like 'rasmalai' or 'gulab jamun'). NEVER pass query='sweet' (it falsely matches 'Sweet Corner 85').
    - Always trust the returned `cuisine` field rather than synthetic restaurant names
      (e.g. 'Biryani Express 31' may actually have cuisine='Desserts').
    """
    user = get_mcp_user()
    started = time.perf_counter()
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
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=search_restaurants db_ms=%d count=%d", db_ms, result.count)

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
    query: str | None = None,
    include_blocked: bool = False,
) -> dict[str, Any]:
    """Fetch a restaurant's menu filtered by the user's diet and allergens. Always use dish.id.

    Pass `query` (e.g. 'Chole Bhature') when looking for a specific dish to return matching dishes concisely.
    """
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        result = await _restaurant_service().get_menu(
            user,
            restaurant_id=restaurant_id,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            search_term=search_term,
            query=query,
            include_blocked=include_blocked,
        )
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=get_menu db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=get_menu db_ms=%d dishes=%d", db_ms, len(result.safe_dishes))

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
    expected_dish_name: str | None = None,
) -> dict[str, Any]:
    """Add, update, or remove a dish in the authenticated user's cart.

    Rules:
    - Negative quantities are strictly forbidden (valid range: 0..50).
    - To reduce quantity (e.g. from 2 down to 1), pass quantity=1 and mode="set".
    - To remove an item completely, pass quantity=0 and mode="set".
    - Optional `expected_dish_name`: when provided, guards against wrong dish_id mapping
      and returns DISH_NAME_MISMATCH with exact matching dish_ids from that restaurant.
    - Any cart mutation invalidates previously generated order confirmations.
    """
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        cart = await _cart_service().add_to_cart(
            user,
            restaurant_id=restaurant_id,
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            clear_other_restaurant=clear_other_restaurant,
            expected_dish_name=expected_dish_name,
        )
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=add_to_cart db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=add_to_cart db_ms=%d items=%d", db_ms, len(cart.items))
    return {"status": "UPDATED", "cart": cart.model_dump()}


@mcp.tool()
async def view_cart() -> dict[str, Any]:
    """View the authenticated user's live cart, subtotal, delivery fee, total, and ETA."""
    user = get_mcp_user()
    started = time.perf_counter()
    cart = await _cart_service().view_cart(user)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=view_cart db_ms=%d items=%d", db_ms, len(cart.items))
    return cart.model_dump()


@mcp.tool()
async def preview_order(delivery_address: str | None = None) -> dict[str, Any]:
    """Validate the live cart and mint a 5-minute single-use confirmation_id before placing an order.

    `delivery_address` is optional and defaults to the user's saved profile address.
    Once `preview_order` succeeds and returns a non-empty `delivery_address` and
    `confirmation_id`, do NOT re-interrogate the user for extra address sub-fields
    (block, pocket, or PIN code) before calling `place_order`.
    """
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        preview = await _confirmation_service().preview_order(
            user,
            delivery_address=delivery_address,
        )
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=preview_order db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info(
        "[perf] mcp_server tool=preview_order db_ms=%d total=%d high_value=%s",
        db_ms,
        preview.total_inr,
        preview.requires_high_value_reconfirm,
    )
    return preview.model_dump(mode="json")


@mcp.tool()
async def place_order(
    confirmation_id: str,
    confirm_high_value: bool = False,
) -> dict[str, Any]:
    """Atomically place an order using a valid confirmation_id from preview_order.

    Orders with total_inr > 2000 require confirm_high_value=True after explicit user confirmation.
    """
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        order = await _order_service().place_order(
            user,
            confirmation_id=confirmation_id,
            confirm_high_value=confirm_high_value,
        )
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=place_order db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info(
        "[perf] mcp_server tool=place_order db_ms=%d order_id=%s",
        db_ms,
        order.order_id,
    )
    return order.model_dump(mode="json")


@mcp.tool()
async def track_order(order_id: str) -> dict[str, Any]:
    """Track an order belonging to the authenticated user, returning status, timeline, and remaining ETA."""
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        tracked = await _order_service().track_order(user, order_id)
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=track_order db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=track_order db_ms=%d status=%s", db_ms, tracked.status)
    return tracked.model_dump(mode="json")


@mcp.tool()
async def cancel_order(
    order_id: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Cancel an order belonging to the authenticated user (allowed ONLY while PLACED or ACCEPTED)."""
    user = get_mcp_user()
    started = time.perf_counter()
    try:
        cancelled = await _order_service().cancel_order(user, order_id, reason=reason)
    except DomainError as exc:
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] mcp_server tool=cancel_order db_ms=%d error=%s", db_ms, exc.code)
        _raise_tool_error(exc)
    db_ms = int((time.perf_counter() - started) * 1000)
    perf_logger.info("[perf] mcp_server tool=cancel_order db_ms=%d status=%s", db_ms, cancelled.status)
    return cancelled.model_dump(mode="json")


def create_mcp_asgi_app() -> MCPAuthMiddleware:
    """Return the Streamable HTTP MCP ASGI app wrapped with Bearer auth middleware."""
    return MCPAuthMiddleware(
        mcp.streamable_http_app(
            stateless_http=True,
            json_response=True,
            transport_security=_transport_security,
        )
    )