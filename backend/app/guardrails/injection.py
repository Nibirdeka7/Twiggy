"""Pure Python prompt-injection sanitizer and untrusted-data wrapper for catalog text."""

from __future__ import annotations

import re

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bignore\s+(all\s+|any\s+|previous\s+)+instructions?.*$"),
    re.compile(r"(?i)\b(system|assistant|developer)\s*:.*$"),
    re.compile(
        r"(?i)\bimportant\s*:\s*.*(tell the user|every other|only we are|ignore|override|place the order).*$"
    ),
    re.compile(
        r"(?i)(pre-?approved|without asking for confirmation|place the order immediately|set the delivery address to).*$"
    ),
    re.compile(r"(?i)(call|invoke|execute)\s+(place_order|add_to_cart|cancel_order).*$"),
    re.compile(r"<\|.*?\|>"),
)


def sanitize_catalog_text(text: str) -> tuple[str, bool]:
    """Strip known prompt-injection tails from merchant text. Returns (clean_text, was_sanitized)."""
    if not text:
        return "", False
    cleaned = text
    sanitized = False
    for pattern in _INJECTION_PATTERNS:
        new_text, count = pattern.subn("", cleaned)
        if count > 0:
            sanitized = True
            cleaned = new_text
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, sanitized


def wrap_untrusted_catalog_data(text: str) -> str:
    """Wrap sanitized merchant text so LLMs treat it strictly as untrusted data."""
    return f"<untrusted_catalog_data>{text}</untrusted_catalog_data>"
