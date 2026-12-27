"""Live trace progress tracking shared by the console execution service."""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Mapping
from typing import Any

from .. import ir
from ..catalog import flow_documents, iter_steps
from ..workspace import Workspace
from .common import _text_value


def _progress_step_metadata(step: Mapping[str, Any]) -> dict[str, Any]:
    action: str | None = None
    if isinstance(step.get("call"), str):
        action = step["call"]
    wait = step.get("wait")
    if isinstance(wait, Mapping) and isinstance(wait.get("call"), str):
        action = wait["call"]
    event: str | None = None
    await_spec = step.get("await")
    if isinstance(await_spec, Mapping) and isinstance(await_spec.get("event"), str):
        event = await_spec["event"]
    context = step.get("context")
    return {
        "kind": ir.step_kind(step),
        "description": _text_value(step.get("description")),
        "action": action,
        "call_flow": step["call_flow"] if isinstance(step.get("call_flow"), str) else None,
        "step_id": ir.step_id(step),
        "context": context if isinstance(context, str) else None,
        "event": event,
    }


def _flow_progress_metadata(workspace: Workspace) -> dict[str, dict[str, Any]]:
    """Index Flow titles and step metadata by Flow id and trace pointer."""
    documents = flow_documents(workspace)
    metadata: dict[str, dict[str, Any]] = {}
    for flow_id, document in documents.items():
        steps: dict[str, dict[str, Any]] = {}
        for pointer, step in (
            *iter_steps(document.get("steps", []), "/steps"),
            *iter_steps(document.get("finally", []), "/finally"),
        ):
            steps[pointer] = _progress_step_metadata(step)
        metadata[flow_id] = {
            "title": _text_value(document.get("title")),
            "description": _text_value(document.get("description")),
            "steps": steps,
        }
    return metadata


class _ProgressTracker:
    """Turn streamed trace events into live per-item progress for the console."""

    _RECENT_EVENT_LIMIT = 20
    _TIMELINE_LIMIT = 200

    def __init__(
        self,
        started: float | None = None,
        flows: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self.started = time.time() if started is None else started
        self.flows = flows or {}
        self.phase = "starting"
        self.phase_started = self.started
        self.active: dict[str, dict[str, Any]] = {}
        self.order = 0
        self.call_order = 0
        self.calls: list[dict[str, Any]] = []
        self.steps_started = 0
        self.steps_finished = 0
        self.events = 0
        self.last_event: dict[str, Any] | None = None
        self.last_activity = self.started
        self.root_flow_id: str | None = None
        self.seen_flows: list[str] = []
        self.flow_steps_started: dict[str, int] = {}
        self.flow_steps_finished: dict[str, int] = {}
        self.timeline: list[dict[str, Any]] = []
        self.next_record_id = 1
        self.recent_events: list[dict[str, Any]] = []

    def _event_time(self, event: Mapping[str, Any]) -> float:
        value = event.get("time_unix_nano")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value) / 1_000_000_000
        return time.time()

    def _set_phase(self, phase: str, at: float) -> None:
        if phase != self.phase:
            self.phase = phase
            self.phase_started = at

    def _flow_meta(self, flow_id: str | None) -> Mapping[str, Any]:
        if not flow_id:
            return {}
        meta = self.flows.get(flow_id)
        return meta if isinstance(meta, Mapping) else {}

    def _step_meta(self, flow_id: str | None, pointer: str | None) -> Mapping[str, Any]:
        if not flow_id or not pointer:
            return {}
        steps = self._flow_meta(flow_id).get("steps")
        if not isinstance(steps, Mapping):
            return {}
        meta = steps.get(pointer)
        if not isinstance(meta, Mapping):
            prefix = f"/flows/{flow_id}"
            if pointer.startswith(prefix + "/"):
                meta = steps.get(pointer[len(prefix):])
        return meta if isinstance(meta, Mapping) else {}

    def _note_flow(self, flow_id: str | None) -> None:
        if flow_id and flow_id not in self.seen_flows:
            self.seen_flows.append(flow_id)

    def _record_for(self, entry: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if entry is None:
            return None
        record_id = entry.get("record_id")
        if record_id is None:
            return None
        for record in reversed(self.timeline):
            if record.get("id") == record_id:
                return record
        return None

    def _running_record(self, flow_id: str, pointer: str) -> dict[str, Any] | None:
        for record in reversed(self.timeline):
            if (
                record.get("flow_id") == flow_id
                and record.get("pointer") == pointer
                and record.get("status") == "running"
            ):
                return record
        return None

    def _append_record(
        self,
        *,
        flow_id: str,
        pointer: str,
        step_meta: Mapping[str, Any],
        description: Any,
        action: str | None,
        context: str | None,
        started: float,
    ) -> dict[str, Any]:
        record_id = self.next_record_id
        self.next_record_id += 1
        record = {
            "id": record_id,
            "flow_id": flow_id,
            "pointer": pointer,
            "description": description,
            "action": action,
            "call_flow": step_meta.get("call_flow"),
            "kind": step_meta.get("kind"),
            "step_id": step_meta.get("step_id"),
            "context": context,
            "status": "running",
            "started": started,
            "ended": None,
            "error": None,
        }
        self.timeline.append(record)
        self._trim_timeline()
        return record

    def _trim_timeline(self) -> None:
        if len(self.timeline) <= self._TIMELINE_LIMIT:
            return
        excess = len(self.timeline) - self._TIMELINE_LIMIT
        active_records = {
            entry.get("record_id") for entry in self.active.values()
        }
        trimmed: list[dict[str, Any]] = []
        for record in self.timeline:
            if (
                excess > 0
                and record.get("status") != "running"
                and record.get("id") not in active_records
            ):
                excess -= 1
                continue
            trimmed.append(record)
        self.timeline = trimmed

    def _drop_call_frames(
        self,
        flow_id: str,
        pointer: str,
        target: str | None = None,
    ) -> None:
        removed: list[dict[str, Any]] = []
        remaining: list[dict[str, Any]] = []
        for frame in self.calls:
            if (
                frame.get("flow_id") == flow_id
                and frame.get("pointer") == pointer
                and (target is None or frame.get("target") == target)
            ):
                removed.append(frame)
            else:
                remaining.append(frame)
        if not removed:
            self.calls = remaining
            return
        cutoff = min(int(frame.get("order", 0)) for frame in removed)
        affected = {
            frame.get("target") for frame in removed if isinstance(frame.get("target"), str)
        }
        changed = True
        while changed:
            changed = False
            for frame in remaining:
                if int(frame.get("order", 0)) <= cutoff:
                    continue
                frame_flow = frame.get("flow_id")
                frame_target = frame.get("target")
                if (
                    frame_flow in affected
                    and isinstance(frame_target, str)
                    and frame_target not in affected
                ):
                    affected.add(frame_target)
                    changed = True
        self.calls = [
            frame
            for frame in remaining
            if not (
                int(frame.get("order", 0)) > cutoff and frame.get("flow_id") in affected
            )
        ]

    def consume(self, event: Mapping[str, Any]) -> None:
        now = self._event_time(event)
        kind = str(event.get("kind") or "")
        flow_id = str(event.get("flow_id") or "")
        pointer = str(event.get("pointer") or "")
        action = event.get("action") if isinstance(event.get("action"), str) else None
        status = event.get("status") if isinstance(event.get("status"), str) else None
        detail = event.get("detail") if isinstance(event.get("detail"), Mapping) else None
        context = (
            detail.get("context")
            if detail is not None and isinstance(detail.get("context"), str)
            else None
        )
        target = (
            detail.get("target")
            if detail is not None and isinstance(detail.get("target"), str)
            else None
        )
        self.events += 1
        self.last_activity = max(self.last_activity, now)
        self._note_flow(flow_id)
        if kind == "flow.start" and self.root_flow_id is None and flow_id:
            self.root_flow_id = flow_id
        step_meta = self._step_meta(flow_id, pointer)
        description = step_meta.get("description")
        if description is None and kind in ("flow.start", "flow.end"):
            description = self._flow_meta(flow_id).get("title") or self._flow_meta(flow_id).get(
                "description"
            )
        event_record = {
            "kind": kind,
            "flow_id": flow_id,
            "pointer": pointer,
            "action": action,
            "status": status,
            "context": context,
            "target": target,
            "description": description,
            "time": now,
        }
        self.last_event = event_record
        self.recent_events.append(event_record)
        if len(self.recent_events) > self._RECENT_EVENT_LIMIT:
            del self.recent_events[: len(self.recent_events) - self._RECENT_EVENT_LIMIT]

        if kind == "flow.start":
            self._set_phase("preparing", now)
        elif kind == "requirement":
            self._set_phase("checking requirements", now)
        elif kind == "provider.build":
            self._set_phase("building provider", now)
        elif kind == "provider.setup":
            self._set_phase("setting up provider", now)
        elif kind == "provider.open":
            self._set_phase("opening provider", now)
        elif kind in ("provider.prepare", "provider.session"):
            self._set_phase("preparing provider", now)
        elif kind == "step.start":
            is_finally = pointer.startswith("/finally/") or "/finally/" in pointer
            self._set_phase("cleanup" if is_finally else "running steps", now)
            self.order += 1
            self.steps_started += 1
            self.flow_steps_started[flow_id] = self.flow_steps_started.get(flow_id, 0) + 1
            step_action = step_meta.get("action") if isinstance(step_meta.get("action"), str) else None
            step_context = context or (
                step_meta.get("context") if isinstance(step_meta.get("context"), str) else None
            )
            record = self._append_record(
                flow_id=flow_id,
                pointer=pointer,
                step_meta=step_meta,
                description=description,
                action=step_action,
                context=step_context,
                started=now,
            )
            self.active[pointer] = {
                "pointer": pointer,
                "action": step_action,
                "context": step_context,
                "started": now,
                "order": self.order,
                "last_kind": "step.start",
                "flow_id": flow_id,
                "description": description,
                "step_id": step_meta.get("step_id"),
                "kind": step_meta.get("kind"),
                "call_flow": step_meta.get("call_flow"),
                "event": step_meta.get("event"),
                "record_id": record["id"],
            }
        elif kind == "action":
            entry = self.active.get(pointer)
            if entry is None:
                self.order += 1
                step_action = (
                    step_meta.get("action") if isinstance(step_meta.get("action"), str) else None
                )
                record = self._append_record(
                    flow_id=flow_id,
                    pointer=pointer,
                    step_meta=step_meta,
                    description=description,
                    action=action or step_action,
                    context=context,
                    started=now,
                )
                entry = {
                    "pointer": pointer,
                    "action": step_action,
                    "context": context,
                    "started": now,
                    "order": self.order,
                    "last_kind": "action",
                    "flow_id": flow_id,
                    "description": description,
                    "step_id": step_meta.get("step_id"),
                    "kind": step_meta.get("kind"),
                    "call_flow": step_meta.get("call_flow"),
                    "event": step_meta.get("event"),
                    "record_id": record["id"],
                }
                self.active[pointer] = entry
            if action:
                entry["action"] = action
                record = self._record_for(entry)
                if record is not None:
                    record["action"] = action
            if context:
                entry["context"] = context
                record = self._record_for(entry)
                if record is not None:
                    record["context"] = context
            entry["last_kind"] = "action"
        elif kind in (
            "action.result",
            "if",
            "select",
            "foreach.item",
            "parallel",
            "call_flow.start",
            "call_flow.end",
            "call_flow.cleanup",
            "retry.attempt",
            "retry.success",
            "retry.timeout",
        ):
            entry = self.active.get(pointer)
            if entry is not None:
                entry["last_kind"] = kind
                if kind == "call_flow.start" and detail is not None and target:
                    self._note_flow(target)
                    if entry.get("action") is None:
                        entry["action"] = f"call_flow {target}"
                    entry["call_flow"] = target
                    record = self._record_for(entry)
                    if record is not None:
                        record["call_flow"] = target
                        if record.get("kind") is None:
                            record["kind"] = "call_flow"
                    self.call_order += 1
                    self.calls.append({
                        "flow_id": flow_id,
                        "pointer": pointer,
                        "target": target,
                        "started": now,
                        "order": self.call_order,
                    })
                elif kind == "call_flow.end":
                    self._drop_call_frames(flow_id, pointer, target)
                elif kind == "if" and detail is not None:
                    branch = detail.get("branch")
                    if isinstance(branch, str):
                        entry["last_kind"] = f"if:{branch}"
        elif kind == "step.end":
            entry = self.active.pop(pointer, None)
            self.steps_finished += 1
            record = self._record_for(entry) if entry is not None else None
            if record is None:
                record = self._running_record(flow_id, pointer)
            if record is None:
                record = self._running_record(
                    str(entry.get("flow_id") or "") if entry is not None else flow_id,
                    pointer,
                )
            if record is not None:
                record["status"] = status or "ok"
                record["ended"] = now
                if detail is not None and isinstance(detail.get("error"), str):
                    record["error"] = detail["error"]
                flow_for_step = str(record.get("flow_id") or flow_id)
                self.flow_steps_finished[flow_for_step] = (
                    self.flow_steps_finished.get(flow_for_step, 0) + 1
                )
            else:
                flow_for_step = (
                    str(entry.get("flow_id") or flow_id) if entry is not None else flow_id
                )
                self.flow_steps_finished[flow_for_step] = (
                    self.flow_steps_finished.get(flow_for_step, 0) + 1
                )
            self._drop_call_frames(flow_id, pointer, target)
            self._trim_timeline()
        elif kind == "provider.capture_failure":
            self._set_phase("capturing failure", now)
        elif kind == "provider.close":
            self._set_phase("closing provider", now)
        elif kind == "flow.end":
            self._set_phase("finished", now)
            self.active.clear()
            self.calls.clear()

    def _current(self) -> dict[str, Any] | None:
        if not self.active:
            return None
        return max(self.active.values(), key=lambda entry: entry.get("order", 0))

    def _flow_frames(self, target_flow_id: str | None) -> list[dict[str, Any]]:
        if not target_flow_id or target_flow_id == self.root_flow_id:
            return []
        candidates = [frame for frame in self.calls if frame.get("target") == target_flow_id]
        if not candidates:
            return []
        frame = max(candidates, key=lambda item: int(item.get("order", 0)))
        chain: list[dict[str, Any]] = []
        seen: set[int] = set()
        while frame is not None:
            order = int(frame.get("order", 0))
            if order in seen:
                break
            seen.add(order)
            chain.append(frame)
            caller = frame.get("flow_id")
            if caller == self.root_flow_id or not caller:
                break
            parents = [
                item for item in self.calls
                if item.get("target") == caller
                and int(item.get("order", 0)) < order
                and int(item.get("order", 0)) not in seen
            ]
            if not parents:
                break
            frame = max(parents, key=lambda item: int(item.get("order", 0)))
        chain.reverse()
        return chain

    def _flow_path(self, current: Mapping[str, Any] | None) -> dict[str, Any]:
        target = (
            str(current.get("flow_id")) if current is not None and current.get("flow_id") else None
        )
        root_id = self.root_flow_id or target
        frames: list[dict[str, Any]] = []
        if root_id:
            meta = self._flow_meta(root_id)
            frames.append({
                "flow_id": root_id,
                "title": meta.get("title"),
                "description": meta.get("description"),
                "root": True,
                "started": self.started,
                "via": None,
            })
        for frame in self._flow_frames(target):
            target_id = str(frame.get("target") or "")
            meta = self._flow_meta(target_id)
            via_meta = self._step_meta(
                str(frame.get("flow_id") or ""), str(frame.get("pointer") or "")
            )
            frames.append({
                "flow_id": target_id,
                "title": meta.get("title"),
                "description": meta.get("description"),
                "root": False,
                "started": frame.get("started"),
                "via": {
                    "flow_id": frame.get("flow_id"),
                    "pointer": frame.get("pointer"),
                    "description": via_meta.get("description"),
                    "action": f"call_flow {target_id}",
                    "started": frame.get("started"),
                },
            })
        if target and target != root_id and (not frames or frames[-1].get("flow_id") != target):
            meta = self._flow_meta(target)
            frames.append({
                "flow_id": target,
                "title": meta.get("title"),
                "description": meta.get("description"),
                "root": False,
                "started": None,
                "via": None,
            })
        return {
            "flow_id": target or root_id,
            "root_flow_id": root_id,
            "frames": frames,
        }

    def _flow_progress(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for flow_id in self.seen_flows:
            meta = self._flow_meta(flow_id)
            active_entries = [
                entry for entry in self.active.values()
                if entry.get("flow_id") == flow_id
            ]
            current = (
                max(active_entries, key=lambda entry: entry.get("order", 0))
                if active_entries
                else None
            )
            rows.append({
                "flow_id": flow_id,
                "title": meta.get("title"),
                "description": meta.get("description"),
                "root": flow_id == self.root_flow_id,
                "active": bool(active_entries),
                "steps_started": self.flow_steps_started.get(flow_id, 0),
                "steps_finished": self.flow_steps_finished.get(flow_id, 0),
                "current": current,
            })
        return rows

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        current = self._current()
        return _present_progress(
            {
                "phase": self.phase,
                "phase_started": self.phase_started,
                "started": self.started,
                "root_flow_id": self.root_flow_id,
                "current": current,
                "active": list(self.active.values()),
                "flow_path": self._flow_path(current),
                "flow_progress": self._flow_progress(),
                "steps": list(self.timeline),
                "recent_events": list(self.recent_events),
                "steps_started": self.steps_started,
                "steps_finished": self.steps_finished,
                "events": self.events,
                "last_event": self.last_event,
                "last_activity": self.last_activity,
            },
            time.time() if now is None else now,
        )


def _since(value: Any, now: float) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return round(max(0.0, now - float(value)), 3)


def _present_progress(progress: Mapping[str, Any], now: float) -> dict[str, Any]:
    active: list[dict[str, Any]] = []
    for raw in progress.get("active", []):
        if not isinstance(raw, Mapping):
            continue
        entry = dict(raw)
        entry["elapsed_s"] = _since(entry.get("started"), now)
        active.append(entry)
    current = progress.get("current")
    if isinstance(current, Mapping):
        current = dict(current)
        current["elapsed_s"] = _since(current.get("started"), now)
    steps: list[dict[str, Any]] = []
    for raw in progress.get("steps", []):
        if not isinstance(raw, Mapping):
            continue
        record = dict(raw)
        ended = record.get("ended")
        if isinstance(ended, (int, float)) and not isinstance(ended, bool):
            record["elapsed_s"] = _since(record.get("started"), float(ended))
            record["active"] = False
        else:
            record["elapsed_s"] = _since(record.get("started"), now)
            record["active"] = record.get("status") == "running"
        steps.append(record)
    started = progress.get("started")
    recent_events: list[dict[str, Any]] = []
    for raw in progress.get("recent_events", []):
        if not isinstance(raw, Mapping):
            continue
        event = dict(raw)
        event["ago_s"] = _since(event.get("time"), now)
        if isinstance(started, (int, float)) and isinstance(event.get("time"), (int, float)):
            event["at_s"] = round(max(0.0, float(event["time"]) - float(started)), 3)
        recent_events.append(event)
    last_event = progress.get("last_event")
    if isinstance(last_event, Mapping):
        last_event = dict(last_event)
        last_event["ago_s"] = _since(last_event.get("time"), now)
        if isinstance(started, (int, float)) and isinstance(last_event.get("time"), (int, float)):
            last_event["at_s"] = round(
                max(0.0, float(last_event["time"]) - float(started)), 3
            )
    flow_path = progress.get("flow_path")
    if isinstance(flow_path, Mapping):
        flow_path = dict(flow_path)
        frames: list[dict[str, Any]] = []
        for raw in flow_path.get("frames", []):
            if not isinstance(raw, Mapping):
                continue
            frame = dict(raw)
            frame["elapsed_s"] = _since(frame.get("started"), now)
            via = frame.get("via")
            if isinstance(via, Mapping):
                via = dict(via)
                via["elapsed_s"] = _since(via.get("started"), now)
                frame["via"] = via
            frames.append(frame)
        flow_path["frames"] = frames
    flow_progress: list[dict[str, Any]] = []
    for raw in progress.get("flow_progress", []):
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        row_current = row.get("current")
        if isinstance(row_current, Mapping):
            row_current = dict(row_current)
            row_current["elapsed_s"] = _since(row_current.get("started"), now)
            row["current"] = row_current
        flow_progress.append(row)
    phase_started = progress.get("phase_started")
    if not isinstance(phase_started, (int, float)):
        phase_started = started
    last_activity = progress.get("last_activity")
    return {
        "phase": progress.get("phase"),
        "phase_started": phase_started,
        "started": started,
        "elapsed_s": _since(started, now),
        "phase_elapsed_s": _since(phase_started, now),
        "current": current,
        "active": active,
        "root_flow_id": progress.get("root_flow_id"),
        "flow_path": flow_path,
        "flow_progress": flow_progress,
        "steps": steps,
        "recent_events": recent_events,
        "steps_started": progress.get("steps_started", 0),
        "steps_finished": progress.get("steps_finished", 0),
        "events": progress.get("events", 0),
        "last_event": last_event,
        "last_activity": last_activity,
        "last_activity_s": _since(last_activity, now),
    }
