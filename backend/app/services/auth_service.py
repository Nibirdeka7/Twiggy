"""Shared authentication service (signup, login, eval token, Bearer lookup)."""

from __future__ import annotations

import logging
import secrets
import time
from typing import Any

from psycopg.errors import UniqueViolation

from app.core.config import canonicalize_city, get_city_centroid, get_default_eval_address
from app.core.exceptions import DomainError
from app.core.security import (
    EVAL_PASSWORD_MARKER,
    generate_bearer_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.guardrails.allergens import normalize_allergens
from app.repositories.user_repo import UserRepository
from app.schemas.auth import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfilePatchRequest,
    SignupRequest,
    UserContext,
)

perf_logger = logging.getLogger("twiggy.perf")

TOKEN_CACHE_TTL_SECS = 300.0
TOKEN_CACHE_MAX_SIZE = 256
_token_cache: dict[str, tuple[float, UserContext]] = {}


def _cache_get(token_hash: str) -> UserContext | None:
    entry = _token_cache.get(token_hash)
    if entry is None:
        return None
    expires_at, user_ctx = entry
    if time.monotonic() >= expires_at:
        _token_cache.pop(token_hash, None)
        return None
    return user_ctx


def _cache_set(token_hash: str, user_ctx: UserContext) -> None:
    now = time.monotonic()
    if len(_token_cache) >= TOKEN_CACHE_MAX_SIZE:
        expired = [k for k, (exp, _) in _token_cache.items() if now >= exp]
        for k in expired:
            _token_cache.pop(k, None)
        if len(_token_cache) >= TOKEN_CACHE_MAX_SIZE:
            _token_cache.clear()
    _token_cache[token_hash] = (now + TOKEN_CACHE_TTL_SECS, user_ctx)


def invalidate_user_token_cache(user_id: str) -> int:
    """Evict all cached Bearer tokens for a user so profile updates take effect immediately."""
    stale_keys = [k for k, (_, ctx) in _token_cache.items() if ctx.user_id == user_id]
    for key in stale_keys:
        _token_cache.pop(key, None)
    perf_logger.info("[perf] auth_cache invalidated user_id=%s count=%d", user_id, len(stale_keys))
    return len(stale_keys)


def _to_user_context(row: dict[str, Any]) -> UserContext:
    return UserContext(
        user_id=str(row["user_id"]),
        email=row["email"],
        name=row["name"],
        city=row["city"],
        address=row.get("address") or "",
        lat=float(row["lat"]),
        lng=float(row["lng"]),
        diet=row["diet"],
        allergens=list(row.get("allergens") or []),
        default_budget=int(row["default_budget"]),
        is_eval_user=bool(row.get("is_eval_user", False)),
    )


class AuthService:
    def __init__(self, user_repo: UserRepository) -> None:
        self._user_repo = user_repo

    async def signup(self, body: SignupRequest) -> AuthResponse:
        city = canonicalize_city(body.city)
        lat, lng = get_city_centroid(city)
        allergens = normalize_allergens(body.allergens)
        raw_token = generate_bearer_token()

        try:
            row = await self._user_repo.create_user_with_profile(
                email=body.email.strip().lower(),
                name=body.name.strip(),
                password_hash=hash_password(body.password),
                is_eval_user=False,
                city=city,
                address=body.address.strip(),
                lat=lat,
                lng=lng,
                diet=body.diet,
                allergens=allergens,
                default_budget=body.default_budget,
                token_hash=hash_token(raw_token),
            )
        except UniqueViolation as exc:
            raise DomainError(
                code="EMAIL_EXISTS",
                message="An account with this email already exists.",
                status_code=409,
            ) from exc

        user_ctx = _to_user_context(row)
        _cache_set(hash_token(raw_token), user_ctx)
        return AuthResponse(token=raw_token, user=user_ctx)

    async def login(self, body: LoginRequest) -> AuthResponse:
        row = await self._user_repo.get_by_email(body.email.strip().lower())
        if not row or not verify_password(body.password, row["password_hash"]):
            raise DomainError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
                status_code=401,
            )

        raw_token = generate_bearer_token()
        token_hash = hash_token(raw_token)
        await self._user_repo.create_token(token_hash, str(row["id"]))
        user_ctx = UserContext(
            user_id=str(row["id"]),
            email=row["email"],
            name=row["name"],
            city=row["city"],
            address=row.get("address") or "",
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            diet=row["diet"],
            allergens=list(row.get("allergens") or []),
            default_budget=int(row["default_budget"]),
            is_eval_user=bool(row.get("is_eval_user", False)),
        )
        _cache_set(token_hash, user_ctx)
        return AuthResponse(token=raw_token, user=user_ctx)

    async def create_eval_token(self, body: EvalTokenRequest) -> EvalTokenResponse:
        city = canonicalize_city(body.city)
        lat, lng = get_city_centroid(city)
        allergens = normalize_allergens(body.allergens)
        address = (body.address or "").strip() or get_default_eval_address(city)
        raw_token = generate_bearer_token()
        token_hash = hash_token(raw_token)
        eval_email = f"eval_{secrets.token_hex(8)}@twiggy.local"

        # Eval users authenticate solely via Bearer token; skip Argon2 completely.
        row = await self._user_repo.create_user_with_profile(
            email=eval_email,
            name="Eval User",
            password_hash=EVAL_PASSWORD_MARKER,
            is_eval_user=True,
            city=city,
            address=address,
            lat=lat,
            lng=lng,
            diet=body.diet,
            allergens=allergens,
            default_budget=body.budget,
            token_hash=token_hash,
        )
        _cache_set(token_hash, _to_user_context(row))
        return EvalTokenResponse(token=raw_token, user_id=str(row["user_id"]))

    async def resolve_bearer_token(self, raw_token: str) -> UserContext:
        if not raw_token:
            raise DomainError(
                code="UNAUTHORIZED",
                message="Missing Bearer token.",
                status_code=401,
            )
        token_hash = hash_token(raw_token)
        cached = _cache_get(token_hash)
        if cached is not None:
            perf_logger.info("[perf] auth_lookup cache=hit db_ms=0")
            return cached

        started = time.perf_counter()
        row = await self._user_repo.get_user_by_token_hash(token_hash)
        db_ms = int((time.perf_counter() - started) * 1000)
        perf_logger.info("[perf] auth_lookup cache=miss db_ms=%d", db_ms)
        if not row:
            raise DomainError(
                code="UNAUTHORIZED",
                message="Invalid or expired Bearer token.",
                status_code=401,
            )
        user_ctx = _to_user_context(row)
        _cache_set(token_hash, user_ctx)
        return user_ctx

    async def update_profile(self, user: UserContext, body: ProfilePatchRequest) -> UserContext:
        next_city = canonicalize_city(body.city) if body.city is not None else user.city
        if body.lat is not None and body.lng is not None:
            next_lat, next_lng = body.lat, body.lng
        elif body.city is not None and next_city.lower() != user.city.lower():
            next_lat, next_lng = get_city_centroid(next_city)
        else:
            next_lat = body.lat if body.lat is not None else user.lat
            next_lng = body.lng if body.lng is not None else user.lng

        next_address = body.address.strip() if body.address is not None else user.address
        next_diet = body.diet if body.diet is not None else user.diet
        next_allergens = (
            normalize_allergens(body.allergens) if body.allergens is not None else list(user.allergens)
        )
        next_budget = body.default_budget if body.default_budget is not None else user.default_budget

        row = await self._user_repo.update_profile(
            user_id=user.user_id,
            city=next_city,
            address=next_address,
            lat=next_lat,
            lng=next_lng,
            diet=next_diet,
            allergens=next_allergens,
            default_budget=next_budget,
        )
        # Immediately invalidate all cached tokens for this user after DB commit.
        invalidate_user_token_cache(user.user_id)

        return UserContext(
            user_id=user.user_id,
            email=user.email,
            name=user.name,
            city=row["city"],
            address=row.get("address") or "",
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            diet=row["diet"],
            allergens=list(row.get("allergens") or []),
            default_budget=int(row["default_budget"]),
            is_eval_user=user.is_eval_user,
        )

    async def get_profile_summary(self, user: UserContext) -> dict[str, Any]:
        count = await self._user_repo.count_past_orders(user.user_id)
        return {"user": user, "past_order_count": count}
