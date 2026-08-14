"""Deterministic secret detection for memory write paths.

The filter intentionally runs before data reaches either Mem0 backend.  It is
not a substitute for a dedicated DLP product, but it blocks common credentials
and private keys without asking an LLM to decide what is sensitive.
"""

from __future__ import annotations

import os
import re
from typing import Any

_PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:proj-|sp-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bm0-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[oprsu]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:Bearer|Token)\s+[A-Za-z0-9._~+/=-]{16,}\b", re.IGNORECASE),
    re.compile(
        r"\b(?:api[_-]?key|access[_-]?token|secret|password|passwd|pwd)\b\s*[:=]\s*[\"']?[^\s\"']{8,}",
        re.IGNORECASE,
    ),
]
_SENSITIVE_KEY = re.compile(r"(?:api[_-]?key|access[_-]?token|secret|password|passwd|pwd)", re.IGNORECASE)


def sensitive_policy() -> str:
    value = os.environ.get("MEM0_SENSITIVE_POLICY", "").strip().lower()
    if not value:
        try:
            from load_settings import load_settings

            value = str(load_settings().get("sensitive_policy", "reject")).lower()
        except (ImportError, OSError, ValueError):
            value = "reject"
    return value if value in {"reject", "redact", "allow"} else "reject"


def find_sensitive_labels(text: str) -> list[str]:
    labels: list[str] = []
    for index, pattern in enumerate(_PATTERNS, start=1):
        if pattern.search(text):
            labels.append(f"pattern-{index}")
    return labels


def sanitize_text(text: str) -> tuple[str, bool]:
    found = False
    sanitized = text
    for pattern in _PATTERNS:
        sanitized, count = pattern.subn("[REDACTED_SECRET]", sanitized)
        found = found or count > 0
    return sanitized, found


def protect_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    policy = sensitive_policy()
    protected: list[dict[str, Any]] = []
    detected = False
    for message in messages:
        copy = dict(message)
        content = str(copy.get("content", ""))
        sanitized, found = sanitize_text(content)
        detected = detected or found
        if policy == "redact":
            copy["content"] = sanitized
        protected.append(copy)
    if policy == "allow":
        return messages, False
    return protected, detected


def protect_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a safe payload or raise ValueError under the reject policy."""
    protected = dict(payload)
    messages = protected.get("messages")
    if isinstance(messages, list):
        safe_messages, detected = protect_messages(messages)
        if detected and sensitive_policy() == "reject":
            raise ValueError("Memory write blocked because the content may contain a secret or credential.")
        protected["messages"] = safe_messages
    text = protected.get("text")
    if isinstance(text, str):
        safe_text, detected = sanitize_text(text)
        if detected and sensitive_policy() == "reject":
            raise ValueError("Memory write blocked because the content may contain a secret or credential.")
        if sensitive_policy() == "redact":
            protected["text"] = safe_text
    metadata = protected.get("metadata")
    if isinstance(metadata, dict):
        protected["metadata"] = _protect_metadata(metadata)
    return protected


def _protect_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    policy = sensitive_policy()
    protected: dict[str, Any] = {}
    for key, value in metadata.items():
        sensitive_key = bool(_SENSITIVE_KEY.search(str(key)))
        if isinstance(value, dict):
            protected[key] = _protect_metadata(value)
        elif isinstance(value, list):
            protected[key] = [
                _protect_metadata(item) if isinstance(item, dict) else _protect_metadata_value(item, sensitive_key)
                for item in value
            ]
        else:
            protected[key] = _protect_metadata_value(value, sensitive_key)
    if policy == "allow":
        return metadata
    return protected


def _protect_metadata_value(value: Any, sensitive_key: bool) -> Any:
    if not isinstance(value, str):
        return value
    sanitized, detected = sanitize_text(value)
    detected = detected or (sensitive_key and bool(value.strip()))
    policy = sensitive_policy()
    if detected and policy == "reject":
        raise ValueError("Memory write blocked because metadata may contain a secret or credential.")
    if detected and policy == "redact":
        return "[REDACTED_SECRET]"
    return sanitized if policy == "redact" else value
