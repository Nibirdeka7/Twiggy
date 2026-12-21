"""Shared authentication service (signup, login, eval token, Bearer lookup)."""

from __future__ import annotations

import secrets
from typing import Any

from psycopg.errors import UniqueViolation

from app.core.config import canonicalize_city, get_city_centroid
from app.core.exceptions import DomainError
from app.core.security import (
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
    SignupRequest,
    UserContext,
)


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

        return AuthResponse(token=raw_token, user=_to_user_context(row))

    async def login(self, body: LoginRequest) -> AuthResponse:
        row = await self._user_repo.get_by_email(body.email.strip().lower())
        if not row or not verify_password(body.password, row["password_hash"]):
            raise DomainError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
                status_code=401,
            )

        raw_token = generate_bearer_token()
        await self._user_repo.create_token(hash_token(raw_token), str(row["id"]))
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
        return AuthResponse(token=raw_token, user=user_ctx)

    async def create_eval_token(self, body: EvalTokenRequest) -> EvalTokenResponse:
        city = canonicalize_city(body.city)
        lat, lng = get_city_centroid(city)
        allergens = normalize_allergens(body.allergens)
        raw_token = generate_bearer_token()
        eval_email = f"eval_{secrets.token_hex(8)}@twiggy.local"

        row = await self._user_repo.create_user_with_profile(
            email=eval_email,
            name="Eval User",
            password_hash=hash_password(secrets.token_urlsafe(24)),
            is_eval_user=True,
            city=city,
            address="",
            lat=lat,
            lng=lng,
            diet=body.diet,
            allergens=allergens,
            default_budget=body.budget,
            token_hash=hash_token(raw_token),
        )
        return EvalTokenResponse(token=raw_token, user_id=str(row["user_id"]))

    async def resolve_bearer_token(self, raw_token: str) -> UserContext:
        if not raw_token:
            raise DomainError(
                code="UNAUTHORIZED",
                message="Missing Bearer token.",
                status_code=401,
            )
        row = await self._user_repo.get_user_by_token_hash(hash_token(raw_token))
        if not row:
            raise DomainError(
                code="UNAUTHORIZED",
                message="Invalid or expired Bearer token.",
                status_code=401,
            )
        return _to_user_context(row)
