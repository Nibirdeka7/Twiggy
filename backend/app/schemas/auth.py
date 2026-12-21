"""Auth and user profile schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    city: str = Field(min_length=1, max_length=80)
    address: str = ""
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, gt=0, le=50000)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(default=500, gt=0, le=50000)


class UserContext(BaseModel):
    user_id: str
    email: str
    name: str
    city: str
    address: str = ""
    lat: float
    lng: float
    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = 500
    is_eval_user: bool = False


class AuthResponse(BaseModel):
    token: str
    user: UserContext


class EvalTokenResponse(BaseModel):
    token: str
    user_id: str
