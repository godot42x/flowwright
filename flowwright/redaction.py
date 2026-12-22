"""Deterministic redaction for evidence, recordings, logs and console views.

Policies are data: sensitive key names (matched recursively in mappings) and text
patterns (matched in strings). The defaults cover common credential shapes, and a
workspace may extend or disable them with its `redaction` block.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from typing import Any

DEFAULT_KEYS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "set-cookie",
    "private_key",
    "access_key",
    "client_secret",
)
DEFAULT_PATTERNS = (
    r"(?i)(?:Bearer|Basic)\s+(?P<secret>[A-Za-z0-9._~+/=-]+)",
    r"(?i)\b(?:password|passwd|secret|token|api[_-]?key|authorization|cookie)"
    r"\s*[:=]\s*(?!Bearer\b|Basic\b)(?P<secret>[^\s,;]+)",
    r"(?i)(https?://[^/\s:@]+:)(?P<secret>[^/\s@]+)(?=@)",
)
DEFAULT_REPLACEMENT = "[REDACTED]"


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", key.lower())


@dataclasses.dataclass(frozen=True)
class Redactor:
    enabled: bool = True
    keys: tuple[str, ...] = DEFAULT_KEYS
    patterns: tuple[str, ...] = DEFAULT_PATTERNS
    replacement: str = DEFAULT_REPLACEMENT

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys", tuple(self.keys))
        object.__setattr__(self, "patterns", tuple(self.patterns))
        if not isinstance(self.replacement, str) or not self.replacement:
            raise ValueError("replacement must be a non-empty string")
        normalized = tuple(sorted({
            value for key in self.keys if key and (value := _normalize_key(key))
        }))
        object.__setattr__(self, "_normalized_keys", normalized)
        compiled = []
        for pattern in self.patterns:
            try:
                compiled.append(re.compile(pattern))
            except re.error as error:
                raise ValueError(f"invalid redaction pattern {pattern!r}: {error}") from error
        object.__setattr__(self, "_compiled", tuple(compiled))

    @classmethod
    def from_config(cls, config: Any) -> "Redactor":
        if config is None:
            return cls()
        if not isinstance(config, Mapping):
            raise ValueError("redaction must be an object")
        unknown = set(config) - {"enabled", "keys", "patterns", "replacement"}
        if unknown:
            raise ValueError(f"unknown redaction key(s): {sorted(unknown)!r}")
        enabled = config.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("redaction.enabled must be a boolean")
        keys = config.get("keys", DEFAULT_KEYS)
        patterns = config.get("patterns", DEFAULT_PATTERNS)
        replacement = config.get("replacement", DEFAULT_REPLACEMENT)
        for label, values in (("keys", keys), ("patterns", patterns)):
            if not isinstance(values, (list, tuple)) or any(
                not isinstance(item, str) or not item for item in values
            ):
                raise ValueError(f"redaction.{label} must be a list of non-empty strings")
        return cls(
            enabled=enabled,
            keys=tuple(keys),
            patterns=tuple(patterns),
            replacement=replacement,
        )

    def _sensitive_key(self, key: Any) -> bool:
        if not isinstance(key, str) or not key:
            return False
        normalized = _normalize_key(key)
        return any(
            normalized == sensitive or normalized.endswith(sensitive)
            for sensitive in self._normalized_keys
        )

    def _replace_match(self, regex: re.Pattern[str], match: re.Match[str]) -> str:
        whole = match.group(0)
        if "secret" not in regex.groupindex:
            return self.replacement
        start, end = match.span("secret")
        start -= match.start()
        end -= match.start()
        return whole[:start] + self.replacement + whole[end:]

    def redact_text(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        output = text
        for regex in self._compiled:
            output = regex.sub(lambda match, pattern=regex: self._replace_match(pattern, match), output)
        return output

    def redact(self, value: Any) -> Any:
        if not self.enabled:
            return value
        if isinstance(value, Mapping):
            redacted: dict[Any, Any] = {}
            for key, item in value.items():
                if self._sensitive_key(key) and item is not None and item != "":
                    redacted[key] = self.replacement
                else:
                    redacted[key] = self.redact(item)
            return redacted
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact(item) for item in value)
        if isinstance(value, str):
            return self.redact_text(value)
        return value

    def disabled(self) -> "Redactor":
        return dataclasses.replace(self, enabled=False)
