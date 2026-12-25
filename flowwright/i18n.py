"""Localized text helpers for Flow titles, descriptions and Action descriptions.

A localized text value is either a plain string (one language, kept verbatim) or an
object mapping language tags to strings, for example::

    {"zh-CN": "打开启动地图", "en": "Open the startup map"}

Lookup prefers the requested language, then its base language (``zh`` matches
``zh-CN``), then ``default``, then the first non-blank value. The console applies
the same rules in JavaScript so switching the UI language switches descriptions.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

DEFAULT_LANGUAGE = "zh"


def is_localized(value: Any) -> bool:
    return isinstance(value, Mapping)


def texts(value: Any) -> list[str]:
    """Return every string carried by a localized value (in declaration order)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [item for item in value.values() if isinstance(item, str)]
    return []


def has_text(value: Any) -> bool:
    """True when a value is a non-blank string or has at least one non-blank locale."""
    return any(item.strip() for item in texts(value))


def normalize_text(value: Any, *, label: str = "text") -> str | dict[str, str]:
    """Validate and normalize author-supplied localized text.

    Strings are stripped. Locale maps are validated (non-empty string keys, string
    values), stripped and stripped of blank entries; an all-blank map becomes ``{}``.
    """
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        cleaned: dict[str, str] = {}
        for key, text in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError(f"{label} locale keys must be non-empty strings")
            if not isinstance(text, str):
                raise ValueError(f"{label} locale {key!r} must be a string")
            stripped = text.strip()
            if stripped:
                cleaned[key.strip()] = stripped
        return cleaned
    raise ValueError(
        f"{label} must be a string or an object mapping locale keys to strings"
    )


def _normalize_language(value: Any) -> str:
    return str(value or "").strip().replace("_", "-").lower()


def resolve_text(value: Any, lang: str | None = None) -> str:
    """Resolve a localized value to one string for *lang* (default Chinese)."""
    if isinstance(value, str):
        return value
    if not isinstance(value, Mapping):
        return ""
    entries = [
        (str(key).replace("_", "-").lower(), text)
        for key, text in value.items()
        if isinstance(text, str)
    ]
    if not entries:
        return ""
    wanted = _normalize_language(lang) or DEFAULT_LANGUAGE
    for key, text in entries:
        if key == wanted and text.strip():
            return text
    base = wanted.split("-", 1)[0]
    for key, text in entries:
        if key == base and text.strip():
            return text
    for key, text in entries:
        if key.split("-", 1)[0] == base and text.strip():
            return text
    for key, text in entries:
        if key == "default" and text.strip():
            return text
    for _key, text in entries:
        if text.strip():
            return text
    return ""
