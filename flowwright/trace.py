"""In-memory trace records for the Step 2 fake executor."""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable
from typing import Any, Iterable, Mapping


@dataclasses.dataclass(frozen=True)
class TraceEvent:
    kind: str
    flow_id: str
    pointer: str
    status: str = "ok"
    action: str | None = None
    detail: dict[str, Any] | None = None
    time_unix_nano: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "flow_id": self.flow_id,
            "pointer": self.pointer,
            "status": self.status,
            "action": self.action,
            "detail": self.detail,
            "time_unix_nano": self.time_unix_nano,
        }


class TraceWriter:
    """Append-only events; parallel branches may append from different threads."""

    def __init__(self, on_event: Callable[[TraceEvent], None] | None = None) -> None:
        self._events: list[TraceEvent] = []
        self._lock = threading.Lock()
        self._on_event = on_event

    def add(
        self,
        kind: str,
        flow_id: str,
        pointer: str,
        *,
        status: str = "ok",
        action: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        event = TraceEvent(kind, flow_id, pointer, status, action, detail, time.time_ns())
        with self._lock:
            self._events.append(event)
        listener = self._on_event
        if listener is not None:
            try:
                listener(event)
            except Exception:
                pass

    def snapshot(self) -> tuple[TraceEvent, ...]:
        with self._lock:
            return tuple(self._events)


def trace_duration_s(trace: Iterable[Any]) -> float | None:
    times: list[int] = []
    for event in trace:
        if isinstance(event, Mapping):
            value = event.get("time_unix_nano", 0)
        else:
            value = getattr(event, "time_unix_nano", 0)
        if isinstance(value, int) and value > 0:
            times.append(value)
    if len(times) < 2:
        return None
    return round(max(0.0, (max(times) - min(times)) / 1_000_000_000), 6)
