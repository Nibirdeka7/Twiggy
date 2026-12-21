"""Authentication and required /api/eval/token routers."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_auth_service, get_current_user
from app.schemas.auth import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    SignupRequest,
    UserContext,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/signup", response_model=AuthResponse, status_code=201)
async def signup(
    body: SignupRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthResponse:
    return await auth_service.signup(body)


@router.post("/auth/login", response_model=AuthResponse)
async def login(
    body: LoginRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthResponse:
    return await auth_service.login(body)


@router.get("/auth/me", response_model=UserContext)
async def me(user: UserContext = Depends(get_current_user)) -> UserContext:
    return user


@router.post("/eval/token", response_model=EvalTokenResponse, status_code=201)
async def create_eval_token(
    body: EvalTokenRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> EvalTokenResponse:
    return await auth_service.create_eval_token(body)
