"""Group order service enforcing participant diet, union-of-allergens, self-edit auth, and split receipts."""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from psycopg.errors import UniqueViolation

from app.core.exceptions import DomainError
from app.guardrails.allergens import check_allergens, normalize_allergens
from app.guardrails.diet import check_diet
from app.guardrails.engine import GuardrailEngine
from app.repositories.cart_repo import CartRepository
from app.repositories.confirmation_repo import ConfirmationRepository
from app.repositories.group_repo import GroupRepository
from app.repositories.order_repo import OrderRepository
from app.repositories.restaurant_repo import RestaurantRepository
from app.schemas.auth import UserContext
from app.schemas.group import (
    AddGroupItemRequest,
    GroupMenuOut,
    GroupParticipantOut,
    GroupPlacedOrderOut,
    GroupRestaurantSummaryOut,
    GroupSessionHostOut,
    GroupSessionPublicOut,
    JoinGroupRequest,
    PatchGroupItemRequest,
    PerPersonSplitOut,
)
from app.schemas.order import OrderEventOut, OrderItemOut
from app.schemas.restaurant import DishOut
from app.services.cart_service import CartService
from app.services.eta_service import haversine_km, travel_minutes
from app.services.order_service import _remaining_eta_mins


def compute_combined_allergens(
    host_allergens: list[str] | None,
    participants: list[dict[str, Any]],
) -> list[str]:
    """Return sorted union of normalized allergens across host and all participants."""
    combined: set[str] = set(normalize_allergens(host_allergens or []))
    for p in participants:
        combined.update(normalize_allergens(p.get("allergens") or []))
    return sorted(combined)


def compute_per_person_split(
    *,
    items: list[Any],
    host_name: str,
    delivery_fee_inr: int,
) -> list[PerPersonSplitOut]:
    """Compute exact integer-rupee per-person split (subtotals + fair delivery share)."""
    subtotals: dict[str, int] = {}
    for item in items:
        owner = (
            item.get("added_by_name")
            if isinstance(item, dict)
            else getattr(item, "added_by_name", None)
        ) or host_name
        if isinstance(item, dict):
            line_total = (
                int(item["line_total_inr"])
                if "line_total_inr" in item and item["line_total_inr"] is not None
                else int(item["unit_price_inr"]) * int(item["quantity"])
            )
        else:
            line_total = int(item.line_total_inr)
        subtotals[owner] = subtotals.get(owner, 0) + line_total

    if not subtotals:
        return []

    names = sorted(subtotals.keys(), key=lambda n: (0 if n == host_name else 1, n.lower()))
    count = len(names)
    base_share = int(delivery_fee_inr) // count
    remainder = int(delivery_fee_inr) % count
    splits: list[PerPersonSplitOut] = []
    for idx, name in enumerate(names):
        share = base_share + (1 if idx < remainder else 0)
        sub = subtotals[name]
        splits.append(
            PerPersonSplitOut(
                name=name,
                subtotal_inr=sub,
                delivery_share_inr=share,
                total_inr=sub + share,
            )
        )
    return splits


def _generate_code() -> str:
    return f"TWIG-{secrets.randbelow(9000) + 1000}"


def _host_user_context(session_row: dict[str, Any]) -> UserContext:
    return UserContext(
        user_id=str(session_row["host_user_id"]),
        email=session_row["host_email"],
        name=session_row["host_name"],
        city=session_row["city"],
        address=session_row.get("address") or "",
        lat=float(session_row["lat"]),
        lng=float(session_row["lng"]),
        diet=session_row["host_diet"],
        allergens=list(session_row.get("host_allergens") or []),
        default_budget=int(session_row["host_budget"]),
    )


def _to_participant_out(row: dict[str, Any]) -> GroupParticipantOut:
    return GroupParticipantOut(
        id=str(row["id"]),
        display_name=row["display_name"],
        diet=row["diet"],
        allergens=list(row.get("allergens") or []),
        joined_at=row["joined_at"],
    )


class GroupService:
    def __init__(
        self,
        group_repo: GroupRepository,
        cart_repo: CartRepository,
        cart_service: CartService,
        restaurant_repo: RestaurantRepository,
        confirmation_repo: ConfirmationRepository,
        order_repo: OrderRepository | None = None,
        guardrails: GuardrailEngine | None = None,
    ) -> None:
        self._group_repo = group_repo
        self._cart_repo = cart_repo
        self._cart_service = cart_service
        self._restaurant_repo = restaurant_repo
        self._confirmation_repo = confirmation_repo
        self._order_repo = order_repo
        self._guardrails = guardrails or GuardrailEngine()

    async def _require_session(self, code: str, *, allow_placed: bool = False) -> dict[str, Any]:
        row = await self._group_repo.get_session_by_code(code)
        if not row:
            raise DomainError(
                code="GROUP_SESSION_NOT_FOUND",
                message=f"Group session '{code}' was not found.",
                status_code=404,
            )
        if allow_placed and row.get("placed_order_id") is not None:
            return row
        if not row["is_active"] or row["expires_at"] <= row["db_now"]:
            raise DomainError(
                code="GROUP_SESSION_EXPIRED",
                message="This group order session has closed or expired.",
                status_code=410,
            )
        return row

    async def _build_restaurants_for_group(
        self,
        host_user: UserContext,
        combined_allergens: list[str],
        current_restaurant_id: str | None,
    ) -> list[GroupRestaurantSummaryOut]:
        open_rests = await self._restaurant_repo.search_open_restaurants(city=host_user.city)
        if current_restaurant_id:
            pinned = [r for r in open_rests if r["id"] == current_restaurant_id]
            if pinned:
                open_rests = pinned
        dishes = await self._restaurant_repo.get_dishes_for_restaurants(
            [r["id"] for r in open_rests]
        )
        by_rest: dict[str, list[dict[str, Any]]] = {}
        for d in dishes:
            by_rest.setdefault(d["restaurant_id"], []).append(d)

        summaries: list[GroupRestaurantSummaryOut] = []
        for r in open_rests:
            safe_dishes: list[dict[str, Any]] = []
            for d in by_rest.get(r["id"], []):
                if (
                    check_allergens(
                        combined_allergens,
                        list(d.get("allergens") or []),
                        d["id"],
                        d["name"],
                    )
                    is not None
                ):
                    continue
                safe_dishes.append(d)
            if not safe_dishes:
                continue
            dist_km = haversine_km(
                host_user.lat, host_user.lng, float(r["lat"]), float(r["lng"])
            )
            t_mins = travel_minutes(dist_km)
            min_prep = min(int(d["prep_minutes"]) for d in safe_dishes)
            min_price = min(int(d["price"]) for d in safe_dishes)

            ranked = sorted(
                safe_dishes,
                key=lambda d: (-float(d["rating"]), int(d["price"]), str(d["id"])),
            )
            samples: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            for d in ranked:
                if d["name"] in seen_names:
                    continue
                seen_names.add(d["name"])
                samples.append(
                    {
                        "id": d["id"],
                        "name": d["name"],
                        "price": int(d["price"]),
                        "spice_level": int(d["spice_level"]),
                        "jain_friendly": bool(d["jain_friendly"]),
                    }
                )
                if len(samples) >= 3:
                    break

            summaries.append(
                GroupRestaurantSummaryOut(
                    id=r["id"],
                    name=r["name"],
                    cuisine=r["cuisine"],
                    rating=float(r["rating"]),
                    eta_mins=min_prep + t_mins,
                    matching_safe_dishes_count=len(safe_dishes),
                    min_safe_dish_price=min_price,
                    sample_dishes=samples,
                )
            )
        summaries.sort(key=lambda x: (x.eta_mins, -x.rating, x.id))
        return summaries

    async def _build_placed_order_out(
        self,
        *,
        order_id: str,
        host_user: UserContext,
    ) -> GroupPlacedOrderOut | None:
        if self._order_repo is None:
            return None
        order, item_rows, event_rows = await self._order_repo.get_order_with_events(
            order_id, host_user.user_id
        )
        if not order:
            return None
        items = [
            OrderItemOut(
                dish_id=r["dish_id"],
                dish_name=r["dish_name"],
                unit_price_inr=int(r["unit_price_inr"]),
                quantity=int(r["quantity"]),
                line_total_inr=int(r["unit_price_inr"]) * int(r["quantity"]),
                added_by_name=r.get("added_by_name"),
            )
            for r in item_rows
        ]
        timeline = [
            OrderEventOut(
                status=e["status"],
                note=e.get("note") or "",
                timestamp=e["created_at"],
            )
            for e in event_rows
        ]
        delivery_fee = int(order["delivery_fee_inr"])
        splits = compute_per_person_split(
            items=items,
            host_name=host_user.name,
            delivery_fee_inr=delivery_fee,
        )
        return GroupPlacedOrderOut(
            order_id=str(order["id"]),
            status=order["status"],
            restaurant_name=order["restaurant_name"],
            eta_mins=int(order["eta_mins"]),
            remaining_eta_mins=_remaining_eta_mins(
                order["status"], int(order["eta_mins"]), order["created_at"], order["db_now"]
            ),
            subtotal_inr=int(order["subtotal_inr"]),
            delivery_fee_inr=delivery_fee,
            total_inr=int(order["total_inr"]),
            items=items,
            timeline=timeline,
            per_person_split=splits,
        )

    async def create_or_get_session(
        self,
        host_user: UserContext,
        *,
        share_origin: str,
    ) -> GroupSessionHostOut:
        cart_id = await self._cart_repo.ensure_cart(host_user.user_id)
        session = await self._group_repo.get_active_session_for_host(host_user.user_id)
        if session is None:
            for _ in range(8):
                try:
                    session = await self._group_repo.create_session(
                        code=_generate_code(),
                        host_user_id=host_user.user_id,
                        cart_id=cart_id,
                        ttl_seconds=7200,
                    )
                    break
                except UniqueViolation:
                    continue
            if session is None:
                raise DomainError(
                    "GROUP_CODE_COLLISION",
                    "Could not allocate a unique group session code. Please retry.",
                    status_code=500,
                )

        participants = await self._group_repo.list_participants(str(session["id"]))
        combined = compute_combined_allergens(host_user.allergens, participants)
        cart = await self._cart_service.view_cart(host_user)
        splits = compute_per_person_split(
            items=cart.items,
            host_name=host_user.name,
            delivery_fee_inr=cart.delivery_fee_inr,
        )
        origin = share_origin.rstrip("/")
        return GroupSessionHostOut(
            code=session["code"],
            share_url=f"{origin}/group/{session['code']}",
            host_name=host_user.name,
            city=host_user.city,
            is_active=bool(session["is_active"]),
            expires_at=session["expires_at"],
            participants=[_to_participant_out(p) for p in participants],
            combined_allergens=combined,
            cart=cart,
            per_person_split=splits,
        )

    async def get_public_session(self, code: str) -> GroupSessionPublicOut:
        row = await self._require_session(code, allow_placed=True)
        host_user = _host_user_context(row)
        participants = await self._group_repo.list_participants(str(row["id"]))
        combined = compute_combined_allergens(host_user.allergens, participants)
        cart = await self._cart_service.view_cart(host_user)

        placed_order: GroupPlacedOrderOut | None = None
        if row.get("placed_order_id") is not None:
            placed_order = await self._build_placed_order_out(
                order_id=str(row["placed_order_id"]),
                host_user=host_user,
            )

        restaurants: list[GroupRestaurantSummaryOut] = []
        locked_restaurant: GroupRestaurantSummaryOut | None = None
        if placed_order is None:
            restaurants = await self._build_restaurants_for_group(
                host_user, combined, row.get("current_restaurant_id")
            )
            if cart.restaurant_id:
                locked_restaurant = next(
                    (r for r in restaurants if r.id == cart.restaurant_id), None
                )

        splits = (
            placed_order.per_person_split
            if placed_order is not None
            else compute_per_person_split(
                items=cart.items,
                host_name=host_user.name,
                delivery_fee_inr=cart.delivery_fee_inr,
            )
        )

        return GroupSessionPublicOut(
            code=row["code"],
            host_name=host_user.name,
            city=host_user.city,
            is_active=bool(row["is_active"]),
            expires_at=row["expires_at"],
            current_restaurant_id=cart.restaurant_id,
            current_restaurant_name=cart.restaurant_name,
            restaurant=locked_restaurant,
            participants=[_to_participant_out(p) for p in participants],
            combined_allergens=combined,
            cart=cart,
            per_person_split=splits,
            restaurants=restaurants,
            placed_order=placed_order,
        )

    async def get_public_menu(
        self,
        code: str,
        restaurant_id: str,
        *,
        participant_name: str | None = None,
        include_blocked: bool = True,
    ) -> GroupMenuOut:
        row = await self._require_session(code, allow_placed=False)
        host_user = _host_user_context(row)
        participants = await self._group_repo.list_participants(str(row["id"]))
        combined = compute_combined_allergens(host_user.allergens, participants)

        participant_diet: str | None = None
        if participant_name and participant_name.strip():
            target_p = participant_name.strip().lower()
            matched_p = next(
                (p for p in participants if p["display_name"].strip().lower() == target_p),
                None,
            )
            if matched_p:
                participant_diet = str(matched_p["diet"])

        rest = await self._restaurant_repo.get_restaurant(restaurant_id)
        if not rest:
            raise DomainError(
                "RESTAURANT_NOT_FOUND",
                f"Restaurant '{restaurant_id}' not found.",
                status_code=404,
            )
        open_v = self._guardrails.check_restaurant_is_open(
            is_open=bool(rest["is_open"]),
            restaurant_id=rest["id"],
            restaurant_name=rest["name"],
        )
        if open_v is not None:
            raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

        dist_km = haversine_km(
            host_user.lat, host_user.lng, float(rest["lat"]), float(rest["lng"])
        )
        t_mins = travel_minutes(dist_km)
        raw_dishes = await self._restaurant_repo.get_menu_dishes(restaurant_id=restaurant_id)

        best_safe: dict[tuple[str, int], DishOut] = {}
        best_blocked: dict[tuple[str, int], DishOut] = {}
        blocked_count = 0
        for d in raw_dishes:
            violation = check_allergens(
                combined,
                list(d.get("allergens") or []),
                d["id"],
                d["name"],
            )
            if violation is None and participant_diet is not None:
                violation = check_diet(
                    participant_diet,
                    d["veg_type"],
                    bool(d["jain_friendly"]),
                    d["id"],
                    d["name"],
                )
            item = DishOut(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=int(d["spice_level"]),
                allergens=list(d.get("allergens") or []),
                price=int(d["price"]),
                prep_minutes=int(d["prep_minutes"]),
                rating=float(d["rating"]),
                eta_mins=int(d["prep_minutes"]) + t_mins,
                blocked_reason=violation.message if violation is not None else None,
            )
            key = (item.name, item.price)
            if violation is not None:
                blocked_count += 1
                if include_blocked and (key not in best_blocked or item.rating > best_blocked[key].rating):
                    best_blocked[key] = item
                continue
            if key not in best_safe or item.rating > best_safe[key].rating:
                best_safe[key] = item

        safe_sorted = sorted(best_safe.values(), key=lambda x: (-x.rating, x.price, x.id))
        blocked_sorted = sorted(best_blocked.values(), key=lambda x: (-x.rating, x.price, x.id))
        return GroupMenuOut(
            restaurant_id=rest["id"],
            restaurant_name=rest["name"],
            cuisine=rest["cuisine"],
            combined_allergens=combined,
            safe_dishes=safe_sorted,
            blocked_dishes=blocked_sorted if include_blocked else [],
            blocked_count=blocked_count,
        )

    async def join_session(self, code: str, body: JoinGroupRequest) -> GroupSessionPublicOut:
        row = await self._require_session(code, allow_placed=False)
        allergens = normalize_allergens(body.allergens)
        await self._group_repo.upsert_participant(
            session_id=str(row["id"]),
            display_name=body.display_name.strip(),
            diet=body.diet,
            allergens=allergens,
        )
        return await self.get_public_session(code)

    async def add_group_item(self, code: str, body: AddGroupItemRequest) -> GroupSessionPublicOut:
        row = await self._require_session(code, allow_placed=False)
        host_user = _host_user_context(row)
        participants = await self._group_repo.list_participants(str(row["id"]))

        target_name = body.participant_name.strip().lower()
        participant = next(
            (p for p in participants if p["display_name"].strip().lower() == target_name),
            None,
        )
        if participant is None:
            raise DomainError(
                code="GROUP_PARTICIPANT_NOT_FOUND",
                message=f"Please join the group order as '{body.participant_name}' before adding items.",
                status_code=400,
            )

        combined_allergens = compute_combined_allergens(host_user.allergens, participants)
        target = await self._cart_repo.get_cart_and_target(
            user_id=host_user.user_id,
            restaurant_id=body.restaurant_id,
            dish_id=body.dish_id,
        )
        if not target or not target.get("target_restaurant_id"):
            raise DomainError(
                "RESTAURANT_NOT_FOUND",
                f"Restaurant '{body.restaurant_id}' not found.",
                status_code=404,
            )

        open_v = self._guardrails.check_restaurant_is_open(
            is_open=bool(target["target_restaurant_is_open"]),
            restaurant_id=target["target_restaurant_id"],
            restaurant_name=target["target_restaurant_name"],
        )
        if open_v is not None:
            raise DomainError(open_v.code, open_v.message, status_code=422, details=open_v.details)

        if not target.get("target_dish_id"):
            raise DomainError(
                "DISH_NOT_FOUND",
                f"Dish '{body.dish_id}' not found at restaurant '{body.restaurant_id}'.",
                status_code=404,
            )

        # 1. Validate against adding participant's diet
        diet_v = check_diet(
            participant["diet"],
            target["veg_type"],
            bool(target["jain_friendly"]),
            target["target_dish_id"],
            target["target_dish_name"],
        )
        if diet_v is not None:
            raise DomainError(diet_v.code, diet_v.message, status_code=422, details=diet_v.details)

        # 2. Validate against UNION of ALL group participants' + host's allergens
        allergen_v = check_allergens(
            combined_allergens,
            list(target.get("allergens") or []),
            target["target_dish_id"],
            target["target_dish_name"],
        )
        if allergen_v is not None:
            alg = str(allergen_v.details.get("allergen") or "")
            raise DomainError(
                code="GUARDRAIL_GROUP_ALLERGEN_CONFLICT",
                message=(
                    f"Blocked for group safety: '{target['target_dish_name']}' contains '{alg}', "
                    f"which conflicts with the group's combined allergen restrictions ({', '.join(combined_allergens)})."
                ),
                status_code=422,
                details={
                    "dish_id": target["target_dish_id"],
                    "dish_name": target["target_dish_name"],
                    "allergen": alg,
                    "combined_allergens": combined_allergens,
                },
            )

        existing_rest_id = target.get("current_restaurant_id")
        switching = bool(existing_rest_id and existing_rest_id != body.restaurant_id)
        if switching and not body.clear_other_restaurant:
            raise DomainError(
                code="CART_RESTAURANT_CONFLICT",
                message=(
                    f"The group cart already has items from '{target.get('current_restaurant_name') or existing_rest_id}'. "
                    "Choose dishes from that restaurant."
                ),
                status_code=409,
                details={
                    "current_restaurant_id": existing_rest_id,
                    "requested_restaurant_id": body.restaurant_id,
                },
            )

        cart_id = str(target["cart_id"]) if target.get("cart_id") else str(row["cart_id"])
        await self._cart_repo.upsert_item_atomic(
            cart_id=cart_id,
            restaurant_id=body.restaurant_id,
            dish_id=body.dish_id,
            quantity=body.quantity,
            mode="increment",
            clear_other_restaurant=switching and body.clear_other_restaurant,
            added_by_name=participant["display_name"],
        )
        await self._confirmation_repo.invalidate_active_confirmations(host_user.user_id)
        return await self.get_public_session(code)

    async def update_group_item(
        self,
        code: str,
        item_id: str,
        body: PatchGroupItemRequest,
    ) -> GroupSessionPublicOut:
        row = await self._require_session(code, allow_placed=False)
        host_user = _host_user_context(row)
        try:
            parsed_id = str(uuid.UUID(str(item_id)))
        except ValueError as exc:
            raise DomainError(
                "CART_ITEM_NOT_FOUND",
                f"Cart item '{item_id}' not found.",
                status_code=404,
            ) from exc

        item = await self._cart_repo.get_item_for_user(
            item_id=parsed_id,
            user_id=host_user.user_id,
        )
        if not item or not item.get("restaurant_id"):
            raise DomainError(
                "CART_ITEM_NOT_FOUND",
                f"Cart item '{item_id}' not found.",
                status_code=404,
            )

        owner = (item.get("added_by_name") or "").strip().lower()
        requester = body.participant_name.strip().lower()
        if not owner or owner != requester:
            raise DomainError(
                code="FORBIDDEN",
                message="You can only edit or remove items that you added yourself.",
                status_code=403,
            )

        await self._cart_repo.upsert_item_atomic(
            cart_id=str(item["cart_id"]),
            restaurant_id=item["restaurant_id"],
            dish_id=item["dish_id"],
            quantity=body.quantity,
            mode="set",
            added_by_name=item["added_by_name"],
        )
        await self._confirmation_repo.invalidate_active_confirmations(host_user.user_id)
        return await self.get_public_session(code)

    async def close_session(self, host_user: UserContext, code: str) -> dict[str, Any]:
        closed = await self._group_repo.close_session(code=code, host_user_id=host_user.user_id)
        if not closed:
            raise DomainError(
                code="GROUP_SESSION_NOT_FOUND",
                message=f"Group session '{code}' not found for this host.",
                status_code=404,
            )
        return {"code": closed["code"], "is_active": False}
