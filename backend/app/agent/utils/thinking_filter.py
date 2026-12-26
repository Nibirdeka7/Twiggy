"""Streaming and batch filter stripping <thinking>...</thinking> blocks safely."""

from __future__ import annotations

import re

_OPEN_TAG = "<thinking>"
_CLOSE_TAG = "</thinking>"
_THINKING_BLOCK_RE = re.compile(r"<thinking>.*?</thinking>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINKING_RE = re.compile(r"<thinking>.*$", re.IGNORECASE | re.DOTALL)
_RESPONSE_TAG_RE = re.compile(r"</?response\s*>", re.IGNORECASE)


def strip_response_wrapper_tags(text: str) -> str:
    """Remove stray <response> / </response> XML wrapper tags emitted by Bedrock."""
    if not text:
        return ""
    return _RESPONSE_TAG_RE.sub("", text).strip()


def strip_thinking_tags(text: str) -> str:
    """Remove all <thinking>...</thinking> blocks, unclosed tails, and stray <response> tags."""
    if not text:
        return ""
    cleaned = _THINKING_BLOCK_RE.sub("", text)
    cleaned = _UNCLOSED_THINKING_RE.sub("", cleaned)
    cleaned = _RESPONSE_TAG_RE.sub("", cleaned)
    return cleaned.strip()


strip_thinking = strip_thinking_tags


def _longest_tag_prefix_len(buf_lower: str, tag: str) -> int:
    """Return length of longest suffix of buf_lower that is a strict prefix of tag."""
    max_check = min(len(buf_lower), len(tag) - 1)
    for k in range(max_check, 0, -1):
        if tag.startswith(buf_lower[-k:]):
            return k
    return 0


class StreamingThinkingFilter:
    """Incremental filter suppressing <thinking>...</thinking> across arbitrary chunk splits."""

    def __init__(self) -> None:
        self._buf = ""
        self._in_thinking = False
        self._stripped_leading_ws = False

    def _emit_clean(self, text: str) -> str:
        if not text:
            return ""
        if not self._stripped_leading_ws:
            text = text.lstrip()
            if text:
                self._stripped_leading_ws = True
        return text

    def feed(self, chunk: str) -> str:
        """Consume a streamed text delta and return only safe, visible output."""
        if not chunk:
            return ""
        self._buf += chunk
        out_parts: list[str] = []

        while self._buf:
            lower = self._buf.lower()
            if not self._in_thinking:
                idx = lower.find(_OPEN_TAG)
                if idx != -1:
                    out_parts.append(self._emit_clean(self._buf[:idx]))
                    self._buf = self._buf[idx + len(_OPEN_TAG) :]
                    self._in_thinking = True
                    continue

                keep = _longest_tag_prefix_len(lower, _OPEN_TAG)
                if keep > 0:
                    safe = self._buf[:-keep]
                    self._buf = self._buf[-keep:]
                    out_parts.append(self._emit_clean(safe))
                    break

                out_parts.append(self._emit_clean(self._buf))
                self._buf = ""
            else:
                idx = lower.find(_CLOSE_TAG)
                if idx != -1:
                    self._buf = self._buf[idx + len(_CLOSE_TAG) :]
                    self._in_thinking = False
                    # Avoid leaving blank lines right after a suppressed thinking block
                    if not self._stripped_leading_ws:
                        self._buf = self._buf.lstrip()
                    continue

                keep = _longest_tag_prefix_len(lower, _CLOSE_TAG)
                self._buf = self._buf[-keep:] if keep > 0 else ""
                break

        return "".join(out_parts)

    def flush(self) -> str:
        """Flush any buffered text at end-of-stream (dropping unclosed <thinking> blocks)."""
        if self._in_thinking:
            self._buf = ""
            return ""
        remaining = self._emit_clean(self._buf)
        self._buf = ""
        return remaining
