"""Export a run trace as OTLP/JSON and validate the document.

No OpenTelemetry package is involved: the output is the OTLP JSON shape a collector
accepts, built from the same trace events the evidence file already has. The validator
is the check that makes "OTel export" testable offline; it rejects broken ids, missing
parents, inverted timestamps and malformed attributes instead of trusting the writer.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .redaction import Redactor
from .trace import TraceEvent

_STATUS = {"ok": 1, "failed": 2, "error": 2}


def _status(event: TraceEvent) -> dict[str, int]:
    code = _STATUS.get(event.status, 0)
    return {"code": code} if code else {}


def _attribute(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return {"key": key, "value": {"stringValue": text}}


def _event_attributes(event: TraceEvent) -> list[dict[str, Any]]:
    attributes = [
        _attribute("flow.event.kind", event.kind),
        _attribute("flow.id", event.flow_id),
    ]
    if event.pointer:
        attributes.append(_attribute("flow.step.pointer", event.pointer))
    if event.action:
        attributes.append(_attribute("flow.action.name", event.action))
    if event.kind == "provider.close":
        attributes.append(_attribute("flow.close.clean", event.status == "ok"))
    if event.detail:
        if event.detail.get("context"):
            attributes.append(_attribute("flow.context", event.detail["context"]))
        if "args" in event.detail:
            attributes.append(_attribute("flow.action.args", event.detail["args"]))
        if "result" in event.detail:
            if event.kind == "provider.capture_failure":
                attributes.append(_attribute("flow.failure_capture", event.detail["result"]))
            else:
                attributes.append(_attribute("flow.action.result", event.detail["result"]))
        if event.detail.get("error"):
            attributes.append(_attribute("flow.error", event.detail["error"]))
        if event.detail.get("reason"):
            attributes.append(_attribute("flow.reason", event.detail["reason"]))
    return attributes


class _Span:
    def __init__(self, name: str, parent: str | None, start: int, event: TraceEvent) -> None:
        self.id = uuid.uuid4().hex[:16]
        self.trace_id = ""
        self.name = name
        self.parent = parent
        self.start = start
        self.end = start
        self.status = _status(event)
        self.attributes = _event_attributes(event)
        self.events: list[dict[str, Any]] = []

    def close(self, event: TraceEvent) -> None:
        self.end = max(self.start, event.time_unix_nano or self.start)
        if event.status in _STATUS:
            self.status = _status(event)
        if event.detail and event.detail.get("error"):
            self.attributes.append(_attribute("flow.error", event.detail["error"]))
        self.events.append({
            "timeUnixNano": str(self.end),
            "name": event.kind,
            "attributes": _event_attributes(event),
        })

    def as_dict(self) -> dict[str, Any]:
        span: dict[str, Any] = {
            "traceId": self.trace_id,
            "spanId": self.id,
            "name": self.name,
            "kind": 1,
            "startTimeUnixNano": str(self.start),
            "endTimeUnixNano": str(self.end),
            "attributes": self.attributes,
            "status": self.status,
        }
        if self.parent:
            span["parentSpanId"] = self.parent
        if self.events:
            span["events"] = self.events
        return span


def _depth(pointer: str) -> int:
    return pointer.count("/")


def _parent(frames: list[tuple[str, int, str, str]], pointer: str, kind: str) -> str | None:
    depth = _depth(pointer)
    if pointer:
        for frame_pointer, frame_depth, span_id, frame_kind in reversed(frames):
            if frame_pointer == pointer and frame_kind == kind == "step":
                return span_id
    candidates = [
        (frame_depth, 1 if frame_kind == "call_flow" else 0, span_id)
        for _frame_pointer, frame_depth, span_id, frame_kind in frames
        if frame_depth < depth
    ]
    if candidates:
        return max(candidates, key=lambda item: (item[0], item[1]))[2]
    return frames[0][2] if frames else None


def build_document(trace: Iterable[TraceEvent], *, flow_id: str) -> dict[str, Any]:
    events = list(trace)
    trace_id = uuid.uuid4().hex
    clock = 1
    for event in events:
        if event.time_unix_nano:
            clock = max(clock, event.time_unix_nano)
    spans: list[_Span] = []
    frames: list[tuple[str, int, str, str]] = []
    flow_span: _Span | None = None
    open_steps: dict[str, _Span] = {}
    open_actions: dict[tuple[str, str], list[_Span]] = {}
    open_calls: dict[str, _Span] = {}

    def make(name: str, parent: str | None, event: TraceEvent, frame: str = "") -> _Span:
        nonlocal clock
        if not event.time_unix_nano:
            clock += 1
        span = _Span(name, parent, event.time_unix_nano or clock, event)
        span.trace_id = trace_id
        spans.append(span)
        if frame:
            frames.append((event.pointer, _depth(event.pointer), span.id, frame))
            if frame == "step":
                open_steps[event.pointer] = span
            elif frame == "call_flow":
                open_calls[event.pointer] = span
        return span

    for event in events:
        kind = event.kind
        if kind == "flow.start":
            flow_span = make(f"flow {flow_id}", None, event)
            frames.append(("", 0, flow_span.id, "flow"))
        elif kind == "flow.end":
            if flow_span is not None:
                flow_span.close(event)
        elif kind == "step.start":
            make(f"step {event.pointer}", _parent(frames, event.pointer, "step"), event, "step")
        elif kind == "step.end":
            span = open_steps.pop(event.pointer, None)
            if span is not None:
                span.close(event)
                frames = [
                    frame for frame in frames
                    if not (frame[1] >= _depth(event.pointer) and frame[3] == "step")
                ]
        elif kind == "action":
            parent = _parent(frames, event.pointer, "step")
            action = make(f"action {event.action or '?'}", parent, event)
            open_actions.setdefault((event.pointer, event.action or ""), []).append(action)
        elif kind == "action.result":
            queue = open_actions.get((event.pointer, event.action or ""), [])
            if queue:
                queue.pop(0).close(event)
        elif kind == "call_flow.start":
            parent = _parent(frames, event.pointer, "step")
            make(f"call_flow {event.detail.get('target', '?')}", parent, event, "call_flow")
        elif kind == "call_flow.end":
            span = open_calls.pop(event.pointer, None)
            if span is not None:
                span.close(event)
                frames = [frame for frame in frames if frame[2] != span.id]
        else:
            target = open_steps.get(event.pointer)
            if target is None:
                candidates = [frame for frame in frames if frame[1] <= _depth(event.pointer)]
                target_id = max(
                    candidates,
                    key=lambda item: (item[1], 1 if item[3] == "call_flow" else 0),
                )[2] if candidates else (flow_span.id if flow_span else None)
                target = next((span for span in spans if span.id == target_id), None)
            if target is None:
                target = flow_span
            if target is not None:
                target.events.append({
                    "timeUnixNano": str(event.time_unix_nano or clock),
                    "name": kind,
                    "attributes": _event_attributes(event),
                })

    for span in open_steps.values():
        span.end = max(span.start, clock)
    for queue in open_actions.values():
        for span in queue:
            span.end = max(span.start, clock)
    for span in open_calls.values():
        span.end = max(span.start, clock)
    resource = {
        "attributes": [
            _attribute("service.name", "flowwright"),
            _attribute("telemetry.sdk.name", "flowwright"),
            _attribute("telemetry.sdk.language", "python"),
            _attribute("telemetry.sdk.version", __version__),
            _attribute("flow.id", flow_id),
        ]
    }
    return {
        "resourceSpans": [{
            "resource": resource,
            "scopeSpans": [{
                "scope": {"name": "flowwright", "version": __version__},
                "spans": [span.as_dict() for span in spans],
            }],
        }],
    }


def write_otel(
    path: Path,
    trace: Iterable[TraceEvent],
    *,
    flow_id: str,
    redactor: Redactor | None = None,
) -> dict[str, Any]:
    document = (redactor or Redactor()).redact(build_document(trace, flow_id=flow_id))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return document


def _hex(value: Any, length: int) -> bool:
    return isinstance(value, str) and len(value) == length and all(
        character in "0123456789abcdef" for character in value.lower()
    )


def validate(document: Any) -> list[str]:
    """Structural OTLP checks; enough to catch a writer that emits unusable spans."""
    problems: list[str] = []
    if not isinstance(document, dict):
        return ["document is not an object"]
    resources = document.get("resourceSpans")
    if not isinstance(resources, list) or not resources:
        return ["resourceSpans must be a non-empty array"]
    seen: set[str] = set()
    parent_ids: set[str] = set()
    span_count = 0
    for resource_index, resource in enumerate(resources):
        if not isinstance(resource, dict):
            problems.append(f"resourceSpans/{resource_index} is not an object")
            continue
        scopes = resource.get("scopeSpans")
        if not isinstance(scopes, list) or not scopes:
            problems.append(f"resourceSpans/{resource_index}.scopeSpans is empty")
            continue
        for scope_index, scope in enumerate(scopes):
            spans = scope.get("spans") if isinstance(scope, dict) else None
            if not isinstance(spans, list) or not spans:
                problems.append(
                    f"resourceSpans/{resource_index}.scopeSpans/{scope_index}.spans is empty"
                )
                continue
            for span_index, span in enumerate(spans):
                where = f"resourceSpans/{resource_index}.scopeSpans/{scope_index}.spans/{span_index}"
                if not isinstance(span, dict):
                    problems.append(f"{where} is not an object")
                    continue
                span_count += 1
                if not _hex(span.get("traceId"), 32):
                    problems.append(f"{where}.traceId is not 32 hex characters")
                span_id = span.get("spanId")
                if not _hex(span_id, 16):
                    problems.append(f"{where}.spanId is not 16 hex characters")
                elif span_id in seen:
                    problems.append(f"{where}.spanId is duplicated")
                else:
                    seen.add(span_id)
                parent = span.get("parentSpanId")
                if parent:
                    if not _hex(parent, 16):
                        problems.append(f"{where}.parentSpanId is not 16 hex characters")
                    else:
                        parent_ids.add(parent)
                if not isinstance(span.get("name"), str) or not span.get("name"):
                    problems.append(f"{where}.name is empty")
                try:
                    start = int(span.get("startTimeUnixNano"))
                    end = int(span.get("endTimeUnixNano"))
                except (TypeError, ValueError):
                    problems.append(f"{where} timestamps are not integers")
                else:
                    if end < start:
                        problems.append(f"{where} ends before it starts")
                status = span.get("status")
                if not isinstance(status, dict) or status.get("code") not in (0, 1, 2):
                    problems.append(f"{where}.status.code is not 0, 1 or 2")
                attributes = span.get("attributes", [])
                if not isinstance(attributes, list):
                    problems.append(f"{where}.attributes is not an array")
                else:
                    for attribute_index, attribute in enumerate(attributes):
                        if not (
                            isinstance(attribute, dict)
                            and isinstance(attribute.get("key"), str)
                            and isinstance(attribute.get("value"), dict)
                            and any(
                                key in attribute["value"]
                                for key in ("stringValue", "intValue", "doubleValue",
                                            "boolValue", "arrayValue", "kvlistValue")
                            )
                        ):
                            problems.append(f"{where}.attributes/{attribute_index} is malformed")
                events = span.get("events", [])
                if not isinstance(events, list):
                    problems.append(f"{where}.events is not an array")
                else:
                    for event_index, event in enumerate(events):
                        if not (
                            isinstance(event, dict)
                            and isinstance(event.get("name"), str)
                            and event.get("name")
                            and isinstance(event.get("timeUnixNano"), str)
                        ):
                            problems.append(f"{where}.events/{event_index} is malformed")
    missing = parent_ids - seen
    if missing:
        problems.append(f"parent span ids not present in the document: {sorted(missing)}")
    if span_count == 0:
        problems.append("document has no spans")
    return problems


def load_and_validate(path: Path) -> tuple[Any, list[str]]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        return None, [f"cannot read {path}: {error}"]
    except json.JSONDecodeError as error:
        return None, [f"{path}:{error.lineno}:{error.colno}: invalid JSON: {error.msg}"]
    return document, validate(document)
