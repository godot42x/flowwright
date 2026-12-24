"""Evidence retention and text truncation limits."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

_TRUNCATION_RESERVE = 40


@dataclasses.dataclass(frozen=True)
class EvidencePolicy:
    keep_runs: int | None = None
    max_trace_events: int | None = None
    max_log_bytes: int | None = None
    max_value_bytes: int | None = None

    @classmethod
    def from_config(cls, config: Any) -> "EvidencePolicy":
        if config is None:
            return cls()
        if not isinstance(config, Mapping):
            raise ValueError("evidence must be an object")
        unknown = set(config) - {
            "keep_runs",
            "max_trace_events",
            "max_log_bytes",
            "max_value_bytes",
        }
        if unknown:
            raise ValueError(f"unknown evidence key(s): {sorted(unknown)!r}")
        values: dict[str, int | None] = {}
        for key in (
            "keep_runs",
            "max_trace_events",
            "max_log_bytes",
            "max_value_bytes",
        ):
            if key not in config:
                values[key] = None
                continue
            value = config[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"evidence.{key} must be a positive integer")
            values[key] = value
        return cls(**values)


def truncate_text(text: str, max_bytes: int | None, *, keep: str = "tail") -> str:
    """Bound UTF-8 text to `max_bytes`, marking the removed prefix or suffix.

    `tail` keeps the end (logs), `head` keeps the start (diagnostics). The result is
    at most `max_bytes` UTF-8 bytes and never splits a multi-byte character.
    """
    if max_bytes is None:
        return text
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    reserve = _TRUNCATION_RESERVE if max_bytes >= _TRUNCATION_RESERVE * 2 else 0
    budget = max_bytes - reserve
    if keep == "tail":
        raw = encoded[len(encoded) - budget:] if budget > 0 else b""
    elif keep == "head":
        raw = encoded[:budget]
    else:
        raise ValueError(f"unknown truncation mode {keep!r}")
    piece = raw.decode("utf-8", errors="ignore")
    omitted = len(encoded) - len(piece.encode("utf-8"))
    marker = f"[truncated {omitted} bytes]\n" if reserve else ""
    if len(marker.encode("utf-8")) > reserve:
        marker = "[truncated]\n"
    if keep == "tail":
        return marker + piece
    return piece + marker
