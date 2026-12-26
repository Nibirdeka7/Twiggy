"""Auth and user profile schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


def _normalize_diet(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = value.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    return cleaned


class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=6, max_length=128)
    city: str = Field(min_length=1, max_length=80)
    address: str = Field(min_length=1, max_length=300)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, gt=0, le=50000)

    @field_validator("address", mode="before")
    @classmethod
    def validate_address(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Delivery address is required.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Delivery address cannot be blank.")
        return cleaned

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: Any) -> Any:
        return _normalize_diet(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(default=500, gt=0, le=50000)
    address: str | None = Field(default=None, max_length=300)

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: Any) -> Any:
        return _normalize_diet(value)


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


class ProfilePatchRequest(BaseModel):
    city: str | None = Field(default=None, min_length=1, max_length=80)
    address: str | None = Field(default=None, max_length=300)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: DietType | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, gt=0, le=50000)

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: Any) -> Any:
        if value is None:
            return None
        return _normalize_diet(value)
