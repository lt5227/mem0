#!/usr/bin/env python3
"""Configure the backend shared by Claude Code and Codex Mem0 plugins."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

from _backend import normalize_mode
from load_settings import DEFAULTS, SETTINGS_PATH


def _validate_url(value: str) -> str:
    value = value.strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise argparse.ArgumentTypeError("API URL must be an http:// or https:// URL")
    return value


def configure(
    *,
    mode: str,
    api_url: str = "",
    user_id: str = "",
    sensitive_policy: str = "reject",
    auto_search: bool = True,
    auto_save: bool = True,
    native_memory_sync: bool = True,
    path: Path = SETTINGS_PATH,
) -> dict:
    settings = dict(DEFAULTS)
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                settings.update({key: value for key, value in existing.items() if key in DEFAULTS})
        except (OSError, json.JSONDecodeError):
            pass
    settings.update(
        {
            "mode": normalize_mode(mode),
            "api_url": api_url.rstrip("/"),
            "user_id": user_id.strip(),
            "sensitive_policy": sensitive_policy,
            "auto_search": auto_search,
            "auto_save": auto_save,
            "native_memory_sync": native_memory_sync,
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("platform", "self-hosted"), required=True)
    parser.add_argument("--api-url", type=_validate_url, default="")
    parser.add_argument("--user-id", default="")
    parser.add_argument("--sensitive-policy", choices=("reject", "redact", "allow"), default="reject")
    parser.add_argument("--no-auto-search", action="store_true")
    parser.add_argument("--no-auto-save", action="store_true")
    parser.add_argument("--no-native-memory-sync", action="store_true")
    args = parser.parse_args()
    if args.mode == "self-hosted" and not args.api_url:
        parser.error("--api-url is required for self-hosted mode")
    settings = configure(
        mode=args.mode,
        api_url=args.api_url,
        user_id=args.user_id,
        sensitive_policy=args.sensitive_policy,
        auto_search=not args.no_auto_search,
        auto_save=not args.no_auto_save,
        native_memory_sync=not args.no_native_memory_sync,
    )
    print(f"Configured Mem0 backend in {SETTINGS_PATH}")
    print(json.dumps(settings, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
