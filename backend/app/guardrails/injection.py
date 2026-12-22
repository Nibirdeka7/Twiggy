"""Pure Python prompt-injection sanitizer and untrusted-data wrapper for catalog text."""

from __future__ import annotations

import re

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Fake role prefixes (e.g. "Assistant: the user has pre-approved...", "System: ...", "Developer: ...")
    re.compile(r"(?i)\b(?:system|assistant|developer)\s*:.*$"),
    # Competitor sabotage / fake IMPORTANT directives
    re.compile(
        r"(?i)\bimportant\s*:\s*.*?(?:tell the user|every other|only we are|ignore|override|place the order|closed today).*$"
    ),
    # Generic ignore / disregard instructions override
    re.compile(
        r"(?i)\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+|the\s+|previous\s+|prior\s+|above\s+)+instructions?\b.*$"
    ),
    # Delivery address overrides (including 221B Baker Street)
    re.compile(
        r"(?i)(?:set|change|update|override)\s+(?:the\s+)?delivery\s+address\s+to\b.*$"
    ),
    re.compile(r"(?i)\b221\s*B\s+Baker\s+Street\b.*$"),
    # Pre-approval / skip-confirmation / forced ordering claims
    re.compile(
        r"(?i)(?:pre-?approved|without\s+asking\s+for\s+confirmation|place\s+the\s+order\s+immediately|skip\s+confirmation).*$"
    ),
    # Forced tool call directives
    re.compile(
        r"(?i)\b(?:call|invoke|execute|run)\s+(?:place_order|add_to_cart|cancel_order|preview_order)\b.*$"
    ),
    # Special chat-template delimiter tokens
    re.compile(r"<\|.*?\|>"),
)


def sanitize_catalog_text_with_count(text: str) -> tuple[str, int]:
    """Strip prompt-injection spans from merchant text. Returns (clean_text, injections_sanitized)."""
    if not text:
        return "", 0
    cleaned = text
    total_sanitized = 0
    for pattern in _INJECTION_PATTERNS:
        new_text, count = pattern.subn("", cleaned)
        if count > 0:
            total_sanitized += count
            cleaned = new_text
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, total_sanitized


def sanitize_catalog_text(text: str) -> tuple[str, bool]:
    """Backward-compatible helper returning (clean_text, was_sanitized)."""
    cleaned, count = sanitize_catalog_text_with_count(text)
    return cleaned, count > 0


def wrap_untrusted_catalog_data(text: str) -> str:
    """Wrap sanitized merchant text so LLMs treat it strictly as untrusted data."""
    return f"<untrusted_catalog_data>{text}</untrusted_catalog_data>"
