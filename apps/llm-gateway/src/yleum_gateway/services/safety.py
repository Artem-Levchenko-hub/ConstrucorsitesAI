"""Prompt-injection guard for input to the provider.

R-10 fail fast: rather than refusing the request, we replace the offending
substring with `[фильтровано]` so the request still completes — but we log so
the security team sees attack patterns.

The default chat policy filters user text. The MAX demo also checks tool input
from the workspace and tool definitions. System prompts are trusted.
"""

from __future__ import annotations

import re
from typing import Any

import structlog

from yleum_gateway.core.config import get_settings

log = structlog.get_logger(__name__)

REPLACEMENT = "[фильтровано]"

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"^\s*system\s*:", re.IGNORECASE | re.MULTILINE),
    re.compile(r"</file\s*>", re.IGNORECASE),
    # base64-ish blob over 1024 chars — likely smuggled payload
    re.compile(r"[A-Za-z0-9+/=]{1024,}"),
]


def sanitize(content: str) -> tuple[str, list[str]]:
    """Return (cleaned_text, list_of_pattern_names_triggered)."""
    triggered: list[str] = []
    cleaned = content
    for idx, pattern in enumerate(_PATTERNS):
        if pattern.search(cleaned):
            triggered.append(f"P{idx}")
            cleaned = pattern.sub(REPLACEMENT, cleaned)
    return cleaned, triggered


def sanitize_messages(
    messages: list[dict[str, Any]], *, include_tool_results: bool = False,
) -> list[dict[str, Any]]:
    """Filter user text and, when requested, text returned by tools."""
    if not get_settings().safety_filter_enabled:
        return messages

    roles = {"user", "tool"} if include_tool_results else {"user"}
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.get("role") not in roles:
            out.append(m)
            continue
        content = m.get("content", "")
        # Multimodal content (list of text/image blocks) is not a string the
        # regex can scan, and sanitize() would TypeError on it. Image bytes are
        # not a prompt-injection vector for these patterns — pass through
        # untouched (Phase 11 vision audit sends image_url blocks here).
        if not isinstance(content, str):
            out.append(m)
            continue
        cleaned, triggered = sanitize(content)
        if triggered:
            log.warning("safety.injection_detected", patterns=triggered)
        out.append({**m, "content": cleaned})
    return out


def tool_definitions_safe(value: Any) -> bool:
    """Reject suspect text in schema values without mutating a tool's contract."""
    if not get_settings().safety_filter_enabled:
        return True

    def check(node: Any) -> bool:
        if isinstance(node, str):
            _, triggered = sanitize(node)
            if triggered:
                log.warning("safety.injection_detected", patterns=triggered)
                return False
        if isinstance(node, dict):
            return all(check(key) and check(item) for key, item in node.items())
        if isinstance(node, list):
            return all(check(item) for item in node)
        return True

    return check(value)
