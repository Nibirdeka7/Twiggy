"""Argon2 password hashing and SHA-256 Bearer token helpers."""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

EVAL_PASSWORD_MARKER = "!eval-token-only"

# Tuned to 16 MiB (down from 64 MiB default) for 512 MB container headroom.
# argon2-cffi reads parameters from stored hashes, keeping existing hashes verifiable.
_password_hasher = PasswordHasher(time_cost=2, memory_cost=16384, parallelism=1)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash (rejects unusable markers)."""
    if not password_hash or password_hash.startswith("!"):
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def generate_bearer_token() -> str:
    """Generate a high-entropy opaque Bearer token."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Return the hex SHA-256 hash stored in user_tokens.token_hash."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
