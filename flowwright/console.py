"""The local Flowwright console: one HTTP server with no web framework.

The console serves a small HTML/CSS/JS workbench plus JSON derived from the workspace:
Flows, static graphs, the Action catalog and evidence runs under `artifact_root`. It can
also submit human-triggered Flow runs through the `flowwright run` CLI seam; the server
keeps one serial execution queue, answers execution state over JSON, and never imports
project provider modules into the console process itself.
"""

from __future__ import annotations

import dataclasses
import ipaddress
import json
import mimetypes
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import fmt, ir, schema, source
from .catalog import build_graph, build_inventory, flow_documents, load_flow
from .errors import FlowwrightError, InputError
from .history import HISTORY_SCHEMA, history_report, prune_history
from .lint import lint_files
from .matrix import SUMMARY_SCHEMA as MATRIX_SUMMARY_SCHEMA, load_matrix
from .otel import build_document, validate as validate_otel
from .process_control import new_process_group_kwargs, terminate_process_tree
from .suite import SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA, load_suite, resolve_suite
from .trace import TraceEvent
from .workspace import Workspace, load_workspace

ASSETS = Path(__file__).with_name("console_assets")
INDEX = ASSETS / "index.html"
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_MAX_BODY_BYTES = 64 * 1024
_MAX_RECENT_EXECUTIONS = 20
_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jsonl": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".bmp": "image/bmp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class ConsoleError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclasses.dataclass(frozen=True)
class Response:
    status: int
    content_type: str
    body: bytes


def _json_response(document: Any, status: int = 200) -> Response:
    payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    return Response(status, "application/json; charset=utf-8", payload.encode("utf-8"))


def _error_response(error: ConsoleError) -> Response:
    return _json_response({"error": str(error)}, error.status)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_trace(path: Path) -> list[Any]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: list[Any] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append({"kind": "unparsed", "detail": {"line": line[:500]}})
    return events


def _execution_environment() -> dict[str, str]:
    environment = dict(os.environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(PACKAGE_ROOT) + (
        os.pathsep + existing if existing else ""
    )
    return environment


def _tail(text: str, limit: int = 2000) -> str:
    stripped = text.strip()
    return stripped[-limit:] if len(stripped) > limit else stripped


def _display_relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


class _ProgressTracker:
    """Turn streamed trace events into live per-item progress for the console."""

    def __init__(self, started: float | None = None) -> None:
        self.phase = "starting"
        self.active: dict[str, dict[str, Any]] = {}
        self.order = 0
        self.steps_started = 0
        self.steps_finished = 0
        self.events = 0
        self.last_event: dict[str, Any] | None = None
        self.last_activity = time.time() if started is None else started

    def consume(self, event: Mapping[str, Any]) -> None:
        now = time.time()
        kind = str(event.get("kind") or "")
        pointer = str(event.get("pointer") or "")
        action = event.get("action") if isinstance(event.get("action"), str) else None
        status = event.get("status") if isinstance(event.get("status"), str) else None
        detail = event.get("detail") if isinstance(event.get("detail"), Mapping) else None
        context = detail.get("context") if detail is not None and isinstance(detail.get("context"), str) else None
        self.events += 1
        self.last_activity = now
        self.last_event = {
            "kind": kind,
            "pointer": pointer,
            "action": action,
            "status": status,
            "context": context,
            "time": now,
        }
        if kind == "flow.start":
            self.phase = "preparing"
        elif kind == "requirement":
            self.phase = "checking requirements"
        elif kind == "provider.build":
            self.phase = "building provider"
        elif kind == "provider.setup":
            self.phase = "setting up provider"
        elif kind == "provider.open":
            self.phase = "opening provider"
        elif kind == "step.start":
            self.phase = "cleanup" if pointer.startswith("/finally/") else "running steps"
            self.order += 1
            self.active[pointer] = {
                "pointer": pointer,
                "action": None,
                "context": context,
                "started": now,
                "order": self.order,
                "last_kind": "step.start",
            }
            self.steps_started += 1
        elif kind == "action":
            entry = self.active.get(pointer)
            if entry is None:
                self.order += 1
                entry = {
                    "pointer": pointer,
                    "action": None,
                    "context": context,
                    "started": now,
                    "order": self.order,
                    "last_kind": "action",
                }
                self.active[pointer] = entry
            if action:
                entry["action"] = action
            if context:
                entry["context"] = context
            entry["last_kind"] = "action"
        elif kind in (
            "action.result",
            "if",
            "select",
            "foreach.item",
            "parallel",
            "call_flow.start",
            "call_flow.end",
            "retry.attempt",
            "retry.success",
            "retry.timeout",
        ):
            entry = self.active.get(pointer)
            if entry is not None:
                entry["last_kind"] = kind
                detail = event.get("detail")
                if kind == "call_flow.start" and isinstance(detail, Mapping):
                    target = detail.get("target")
                    if isinstance(target, str) and entry.get("action") is None:
                        entry["action"] = f"call_flow {target}"
                elif kind == "if" and isinstance(detail, Mapping):
                    branch = detail.get("branch")
                    if isinstance(branch, str):
                        entry["last_kind"] = f"if:{branch}"
        elif kind == "step.end":
            self.active.pop(pointer, None)
            self.steps_finished += 1
        elif kind == "provider.capture_failure":
            self.phase = "capturing failure"
        elif kind == "provider.close":
            self.phase = "closing provider"
        elif kind == "flow.end":
            self.phase = "finished"
            self.active.clear()

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        return _present_progress(
            {
                "phase": self.phase,
                "current": self._current(),
                "active": list(self.active.values()),
                "steps_started": self.steps_started,
                "steps_finished": self.steps_finished,
                "events": self.events,
                "last_event": self.last_event,
                "last_activity": self.last_activity,
            },
            time.time() if now is None else now,
        )

    def _current(self) -> dict[str, Any] | None:
        if not self.active:
            return None
        return max(self.active.values(), key=lambda entry: entry.get("order", 0))


def _present_progress(progress: Mapping[str, Any], now: float) -> dict[str, Any]:
    active: list[dict[str, Any]] = []
    for raw in progress.get("active", []):
        if not isinstance(raw, Mapping):
            continue
        entry = dict(raw)
        started = entry.get("started")
        entry["elapsed_s"] = (
            round(max(0.0, now - float(started)), 3)
            if isinstance(started, (int, float))
            else None
        )
        active.append(entry)
    current = progress.get("current")
    if isinstance(current, Mapping):
        current = dict(current)
        started = current.get("started")
        current["elapsed_s"] = (
            round(max(0.0, now - float(started)), 3)
            if isinstance(started, (int, float))
            else None
        )
    last_activity = progress.get("last_activity")
    return {
        "phase": progress.get("phase"),
        "current": current,
        "active": active,
        "steps_started": progress.get("steps_started", 0),
        "steps_finished": progress.get("steps_finished", 0),
        "events": progress.get("events", 0),
        "last_event": progress.get("last_event"),
        "last_activity_s": (
            round(max(0.0, now - float(last_activity)), 3)
            if isinstance(last_activity, (int, float))
            else None
        ),
    }


class ConsoleExecutor:
    """One serial queue of `flowwright run` child processes for the console."""

    def __init__(self, workspace: Workspace, flows: Mapping[str, Mapping[str, Any]]) -> None:
        if workspace.path is None:
            raise ValueError("console execution requires a workspace loaded from a file")
        if workspace.artifact_root is None:
            raise ValueError("console execution requires a workspace artifact_root")
        self.workspace = workspace
        self.flows = flows
        self._lock = threading.Lock()
        self._jobs: list[dict[str, Any]] = []
        self._active_id: str | None = None
        self._cancel: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._closing = False

    def _find_locked(self, job_id: str) -> dict[str, Any]:
        for job in self._jobs:
            if job["id"] == job_id:
                return job
        raise ConsoleError(404, f"unknown execution: {job_id}")

    def _snapshot_locked(self, job: Mapping[str, Any]) -> dict[str, Any]:
        now = time.time()
        items = []
        counts = {
            "pending": 0,
            "running": 0,
            "passed": 0,
            "failed": 0,
            "error": 0,
            "cancelled": 0,
        }
        for item in job["items"]:
            status = str(item["status"])
            counts[status] = counts.get(status, 0) + 1
            started = item.get("started")
            finished = item.get("finished")
            duration_s = None
            if started is not None:
                duration_s = round(max(0.0, (finished if finished is not None else now) - started), 3)
            progress = item.get("progress")
            items.append({
                "flow_id": item["flow_id"],
                "status": status,
                "exit_code": item.get("exit_code"),
                "started": started,
                "finished": finished,
                "duration_s": duration_s,
                "run_name": item.get("run_name"),
                "error": item.get("error"),
                "error_category": item.get("error_category"),
                "progress": (
                    _present_progress(progress, now)
                    if isinstance(progress, Mapping)
                    else None
                ),
            })
        started = job.get("started")
        finished = job.get("finished")
        duration_s = None
        if started is not None:
            duration_s = round(max(0.0, (finished if finished is not None else now) - started), 3)
        return {
            "id": job["id"],
            "status": job["status"],
            "created": job["created"],
            "started": started,
            "finished": finished,
            "duration_s": duration_s,
            "flows": list(job["flows"]),
            "approvals": list(job["approvals"]),
            "totals": counts,
            "items": items,
        }

    def submit(self, flow_ids: Sequence[str], approvals: Sequence[str]) -> dict[str, Any]:
        with self._lock:
            if self._closing:
                raise ConsoleError(503, "console is shutting down")
            if self._active_id is not None:
                raise ConsoleError(409, f"execution {self._active_id} is already running")
            job_id = uuid.uuid4().hex[:12]
            now = time.time()
            job = {
                "id": job_id,
                "status": "running",
                "created": now,
                "started": now,
                "finished": None,
                "flows": list(flow_ids),
                "approvals": list(approvals),
                "items": [
                    {
                        "flow_id": flow_id,
                        "status": "pending",
                        "exit_code": None,
                        "started": None,
                        "finished": None,
                        "run_name": None,
                        "error": None,
                        "error_category": None,
                        "progress": None,
                    }
                    for flow_id in flow_ids
                ],
            }
            self._jobs.insert(0, job)
            self._jobs = self._jobs[:_MAX_RECENT_EXECUTIONS]
            cancel = threading.Event()
            self._active_id = job_id
            self._cancel = cancel
            self._thread = threading.Thread(
                target=self._run_job,
                args=(job, list(approvals), cancel),
                name=f"flowwright-console-{job_id}",
                daemon=True,
            )
            self._thread.start()
            return self._snapshot_locked(job)

    def _update_item(self, job: dict[str, Any], index: int, **fields: Any) -> None:
        with self._lock:
            job["items"][index].update(fields)

    def _run_job(
        self,
        job: dict[str, Any],
        approvals: list[str],
        cancel: threading.Event,
    ) -> None:
        cancelled = False
        try:
            for index, item in enumerate(job["items"]):
                if cancel.is_set():
                    self._update_item(
                        job, index, status="cancelled", finished=time.time()
                    )
                    cancelled = True
                    continue
                self._update_item(job, index, status="running", started=time.time())
                try:
                    outcome = self._run_flow(
                        str(item["flow_id"]),
                        approvals,
                        cancel,
                        on_progress=lambda progress, item_index=index: self._update_item(
                            job, item_index, progress=progress
                        ),
                    )
                except Exception as error:  # one failed Flow must not stop the batch
                    outcome = {
                        "status": "error",
                        "exit_code": None,
                        "run_name": None,
                        "error": f"{type(error).__name__}: {error}",
                        "error_category": "infrastructure",
                    }
                if outcome.get("status") == "cancelled":
                    cancelled = True
                outcome.setdefault("finished", time.time())
                self._update_item(job, index, **outcome)
        finally:
            with self._lock:
                job["status"] = "cancelled" if cancelled else "completed"
                job["finished"] = time.time()
                if self._active_id == job["id"]:
                    self._active_id = None
                    self._cancel = None
                    self._thread = None

    def _run_flow(
        self,
        flow_id: str,
        approvals: Sequence[str],
        cancel: threading.Event,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        argv = [
            sys.executable,
            "-m",
            "flowwright",
            "run",
            flow_id,
            "--workspace",
            str(self.workspace.path),
            "--artifacts",
            str(self.workspace.artifact_root),
        ]
        for action in approvals:
            argv.extend(["--allow-danger", action])
        progress_path: Path | None = None
        tracker: _ProgressTracker | None = None
        progress_pos = 0
        progress_partial = b""
        if on_progress is not None:
            descriptor, raw_path = tempfile.mkstemp(
                prefix="flowwright-progress-", suffix=".jsonl"
            )
            os.close(descriptor)
            progress_path = Path(raw_path)
            argv.extend(["--progress", raw_path])
            tracker = _ProgressTracker(time.time())

        def drain_progress() -> None:
            nonlocal progress_pos, progress_partial
            if progress_path is None or tracker is None:
                return
            try:
                data = progress_path.read_bytes()
            except OSError:
                return
            if len(data) <= progress_pos:
                return
            chunk = data[progress_pos:]
            progress_pos = len(data)
            pending = progress_partial + chunk
            lines = pending.split(b"\n")
            progress_partial = lines.pop()
            for raw in lines:
                if not raw.strip():
                    continue
                try:
                    event = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(event, Mapping):
                    tracker.consume(event)
                    if on_progress is not None:
                        on_progress(tracker.snapshot())

        try:
            with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                try:
                    process = subprocess.Popen(
                        argv,
                        stdin=subprocess.DEVNULL,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        env=_execution_environment(),
                        **new_process_group_kwargs(),
                    )
                except OSError as error:
                    return {
                        "status": "error",
                        "exit_code": None,
                        "run_name": None,
                        "error": f"cannot start flowwright run: {error}",
                        "error_category": "infrastructure",
                    }
                cancelled = False
                while process.poll() is None:
                    drain_progress()
                    if cancel.wait(0.1):
                        cancelled = True
                        terminate_process_tree(process, 2.0)
                        break
                drain_progress()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    terminate_process_tree(process, 2.0)
                drain_progress()
                stdout_file.seek(0)
                stderr_file.seek(0)
                stdout = stdout_file.read().decode("utf-8", errors="replace")
                stderr = stderr_file.read().decode("utf-8", errors="replace")
        finally:
            if progress_path is not None:
                try:
                    progress_path.unlink()
                except OSError:
                    pass
        if cancelled:
            return {
                "status": "cancelled",
                "exit_code": process.returncode,
                "run_name": None,
                "error": None,
                "error_category": None,
            }
        payload: dict[str, Any] | None = None
        text = stdout.strip()
        if text:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                payload = parsed
        run_dir: Path | None = None
        outcome: dict[str, Any] = {}
        artifact_root = self.workspace.artifact_root
        if payload is not None and isinstance(payload.get("artifacts"), str):
            candidate = Path(payload["artifacts"])
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = None
            if (
                resolved is not None
                and artifact_root is not None
                and resolved.is_relative_to(artifact_root.resolve())
                and resolved.is_dir()
            ):
                run_dir = resolved
                document = _read_json(run_dir / "outcome.json")
                if isinstance(document, dict):
                    outcome = document
        status = payload.get("status") if payload is not None else None
        if status not in ("passed", "failed", "error"):
            status = outcome.get("status")
        if status not in ("passed", "failed", "error"):
            status = "passed" if process.returncode == 0 else (
                "failed" if process.returncode == 1 else "error"
            )
        error: str | None = None
        candidates = [outcome.get("error")]
        if payload is not None:
            candidates.append(payload.get("error"))
        for candidate_error in candidates:
            if isinstance(candidate_error, str) and candidate_error:
                error = candidate_error
                break
        if error is None and process.returncode not in (0, None) and stderr.strip():
            error = _tail(stderr)
        category = outcome.get("error_category")
        return {
            "status": status,
            "exit_code": process.returncode,
            "run_name": run_dir.name if run_dir is not None else None,
            "error": error,
            "error_category": category if isinstance(category, str) else None,
        }

    def executions(self) -> dict[str, Any]:
        with self._lock:
            active = (
                self._snapshot_locked(self._find_locked(self._active_id))
                if self._active_id is not None
                else None
            )
            recent = [
                self._snapshot_locked(job)
                for job in self._jobs[:10]
                if job["id"] != self._active_id
            ]
        return {
            "schema": "flowwright.console.executions/v1",
            "active": active,
            "recent": recent,
        }

    def execution(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked(self._find_locked(job_id))

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._find_locked(job_id)
            if job["id"] != self._active_id:
                raise ConsoleError(409, f"execution {job_id} is not running")
            if self._cancel is not None:
                self._cancel.set()
            return self._snapshot_locked(job)

    def close(self) -> None:
        with self._lock:
            self._closing = True
            if self._cancel is not None:
                self._cancel.set()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)


class ConsoleState:
    """Derived data and the serial Flow execution queue for one workspace."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.redactor = workspace.redactor
        self.inventory = build_inventory(workspace)
        self._flows = {row["id"]: row for row in self.inventory["flows"]}
        self._collection_cache: list[dict[str, Any]] | None = None
        self._executor: ConsoleExecutor | None = None
        if workspace.path is not None and workspace.artifact_root is not None:
            self._executor = ConsoleExecutor(workspace, self._flows)

    def _respond_json(self, document: Any, status: int = 200) -> Response:
        return _json_response(self.redactor.redact(document), status)

    def respond(self, path: str, query: str = "") -> Response:
        if path in ("/", "/index.html"):
            return Response(200, "text/html; charset=utf-8", INDEX.read_bytes())
        if path == "/app.css":
            return Response(200, "text/css; charset=utf-8", (ASSETS / "app.css").read_bytes())
        if path == "/app.js":
            return Response(200, "text/javascript; charset=utf-8", (ASSETS / "app.js").read_bytes())
        if path == "/favicon.ico":
            return Response(204, "image/x-icon", b"")
        if path in ("/editor", "/editor.html"):
            return Response(200, "text/html; charset=utf-8", (ASSETS / "editor.html").read_bytes())
        if path == "/editor.js":
            return Response(200, "text/javascript; charset=utf-8", (ASSETS / "editor.js").read_bytes())
        if path == "/editor.css":
            return Response(200, "text/css; charset=utf-8", (ASSETS / "editor.css").read_bytes())
        if path == "/api/editor/schema":
            return self._respond_json(self.editor_schema())
        if path == "/api/overview":
            return self._respond_json(self.overview())
        if path == "/api/flows":
            return self._respond_json({"schema": "flowwright.console.flows/v1",
                                       "flows": self.inventory["flows"]})
        if path == "/api/suites":
            return self._respond_json({"schema": "flowwright.console.suites/v1",
                                       "suites": self.inventory["suites"]})
        if path == "/api/collections":
            return self._respond_json(self.collections())
        if path.startswith("/api/flows/") and path.endswith("/document"):
            flow_id = unquote(path[len("/api/flows/"):-len("/document")])
            if not flow_id or "/" in flow_id:
                raise ConsoleError(404, f"unknown Flow: {flow_id}")
            return self._respond_json(self.flow_document(flow_id))
        if path.startswith("/api/flows/"):
            return self._respond_json(self.flow_detail(unquote(path[len("/api/flows/"):])))
        if path == "/api/actions":
            return self._respond_json(self.workspace.catalog.snapshot())
        if path == "/api/executions":
            return self._respond_json(self.executions())
        if path.startswith("/api/executions/"):
            return self._respond_json(
                self.execution_detail(unquote(path[len("/api/executions/"):]))
            )
        if path == "/api/history":
            return self._respond_json(self.history())
        if path == "/api/runs":
            return self._respond_json(self.runs())
        if path == "/api/runs/compare":
            params = parse_qs(query)
            left = params.get("left", [""])[0]
            right = params.get("right", [""])[0]
            if not left or not right:
                raise ConsoleError(400, "compare needs ?left=NAME&right=NAME")
            return self._respond_json(self.compare_runs(left, right))
        if path == "/api/test-plans":
            return self._respond_json(self.test_plans())
        if path.startswith("/api/test-plans/"):
            return self._respond_json(
                self.test_plan_detail(unquote(path[len("/api/test-plans/"):]))
            )
        if path == "/api/matrices":
            return self._respond_json(self.matrices())
        if path.startswith("/api/matrices/"):
            return self._respond_json(self.matrix_detail(unquote(path[len("/api/matrices/"):])))
        if path == "/api/suite-results":
            return self._respond_json(self.suite_results())
        if path.startswith("/api/suite-results/"):
            return self._respond_json(
                self.suite_result_detail(unquote(path[len("/api/suite-results/"):]))
            )
        if path.startswith("/api/runs/"):
            rest = path[len("/api/runs/"):]
            if "/file/" in rest:
                name, relative = rest.split("/file/", 1)
                return self.run_file(unquote(name), relative)
            if rest.endswith("/otel"):
                return self._respond_json(self.run_otel(unquote(rest[:-5])))
            return self._respond_json(self.run_detail(unquote(rest)))
        raise ConsoleError(404, f"not found: {path}")

    def _execution_unavailable_reason(self) -> str | None:
        if self.workspace.path is None:
            return "workspace was not loaded from a file"
        if self.workspace.artifact_root is None:
            return "workspace has no artifact_root"
        return None

    def executions(self) -> dict[str, Any]:
        if self._executor is None:
            reason = self._execution_unavailable_reason()
            return {
                "schema": "flowwright.console.executions/v1",
                "available": False,
                "reason": reason,
                "active": None,
                "recent": [],
            }
        document = self._executor.executions()
        document["available"] = True
        document["reason"] = None
        return document

    def execution_detail(self, job_id: str) -> dict[str, Any]:
        if self._executor is None:
            raise ConsoleError(404, f"unknown execution: {job_id}")
        return {
            "schema": "flowwright.console.execution/v1",
            "execution": self._executor.execution(job_id),
        }

    def start_execution(self, document: Mapping[str, Any]) -> dict[str, Any]:
        if self._executor is None:
            raise ConsoleError(400, self._execution_unavailable_reason() or "execution unavailable")
        raw_flows = document.get("flows")
        if not isinstance(raw_flows, list) or not raw_flows:
            raise ConsoleError(400, "execution body needs a non-empty 'flows' list")
        if len(raw_flows) > 1000:
            raise ConsoleError(400, "too many Flows in one execution")
        flows: list[str] = []
        seen: set[str] = set()
        for value in raw_flows:
            if not isinstance(value, str) or not value:
                raise ConsoleError(400, "each Flow id must be a non-empty string")
            if value in seen:
                raise ConsoleError(400, f"duplicate Flow in execution: {value}")
            seen.add(value)
            row = self._flows.get(value)
            if row is None:
                raise ConsoleError(404, f"unknown Flow: {value}")
            if not row.get("runnable"):
                raise ConsoleError(400, f"Flow {value!r} is reusable and cannot be run directly")
            if not isinstance(row.get("provider"), str) or not row["provider"]:
                if not row.get("contexts"):
                    raise ConsoleError(
                        400, f"Flow {value!r} has no run.provider or run.contexts"
                    )
            flows.append(value)
        allowed: list[str] = []
        for flow_id in flows:
            for action in self._flows[flow_id].get("danger", []):
                spec = self.workspace.catalog.get(action)
                if (
                    isinstance(spec, Mapping)
                    and spec.get("danger") == "destructive"
                    and action not in allowed
                ):
                    allowed.append(action)
        raw_approvals = document.get("approvals", [])
        if raw_approvals is None:
            raw_approvals = []
        if not isinstance(raw_approvals, list):
            raise ConsoleError(400, "'approvals' must be a list of Action names")
        approvals: list[str] = []
        for value in raw_approvals:
            if not isinstance(value, str) or not value:
                raise ConsoleError(400, "each approval must be a non-empty Action name")
            if value not in allowed:
                raise ConsoleError(
                    400,
                    f"approval {value!r} is not a destructive Action of the selected Flows",
                )
            if value not in approvals:
                approvals.append(value)
        return self._executor.submit(flows, approvals)

    def respond_post(self, path: str, body: bytes, content_type: str) -> Response:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise ConsoleError(415, "console writes require Content-Type: application/json")
        if path.startswith("/api/flows/") and path.endswith("/document"):
            flow_id = unquote(path[len("/api/flows/"):-len("/document")])
            if not flow_id or "/" in flow_id:
                raise ConsoleError(404, f"unknown Flow: {flow_id}")
            try:
                document = json.loads(body.decode("utf-8")) if body else None
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ConsoleError(400, f"invalid JSON body: {error}") from error
            if not isinstance(document, dict):
                raise ConsoleError(400, "save body must be a JSON object")
            status, payload = self.save_flow_document(flow_id, document)
            return self._respond_json(payload, status)
        if path == "/api/history/prune":
            try:
                document = json.loads(body.decode("utf-8")) if body else {}
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ConsoleError(400, f"invalid JSON body: {error}") from error
            if not isinstance(document, dict):
                raise ConsoleError(400, "prune body must be a JSON object")
            return self._respond_json(self.prune_history(document))
        if path == "/api/executions":
            try:
                document = json.loads(body.decode("utf-8")) if body else None
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ConsoleError(400, f"invalid JSON body: {error}") from error
            if not isinstance(document, dict):
                raise ConsoleError(400, "execution body must be a JSON object")
            return self._respond_json(
                {
                    "schema": "flowwright.console.execution/v1",
                    "execution": self.start_execution(document),
                },
                202,
            )
        if path.startswith("/api/executions/") and path.endswith("/cancel"):
            job_id = unquote(path[len("/api/executions/"):-len("/cancel")])
            if not job_id or "/" in job_id:
                raise ConsoleError(404, f"unknown execution: {job_id}")
            if self._executor is None:
                raise ConsoleError(409, "execution is unavailable")
            return self._respond_json({
                "schema": "flowwright.console.execution/v1",
                "execution": self._executor.cancel(job_id),
            })
        raise ConsoleError(404, f"not found: {path}")

    def close(self) -> None:
        if self._executor is not None:
            self._executor.close()

    def overview(self) -> dict[str, Any]:
        flows = self.inventory["flows"]
        runs = self._run_rows()
        matrices = self._matrix_rows()
        suite_results = self._suite_result_rows()
        by_status: dict[str, int] = {}
        for run in runs:
            key = str(run.get("status") or "unknown")
            by_status[key] = by_status.get(key, 0) + 1
        return {
            "schema": "flowwright.console.overview/v1",
            "workspace": {
                "root": str(self.workspace.root),
                "path": str(self.workspace.path) if self.workspace.path else None,
                "roots": [str(path) for path in self.workspace.roots],
                "artifact_root": str(self.workspace.artifact_root)
                if self.workspace.artifact_root
                else None,
                "registry_version": self.workspace.catalog.registry_version,
            },
            "flows": {
                "total": len(flows),
                "runnable": sum(1 for flow in flows if flow["runnable"]),
                "reusable": sum(1 for flow in flows if not flow["runnable"]),
                "unreachable": self.inventory["unreachable"],
                "duplicates": self.inventory["duplicates"],
                "cycles": self.inventory["cycles"],
            },
            "actions": {
                "total": len(self.inventory["actions"]),
                "required_uncovered": self.inventory["coverage"]["required_uncovered"],
                "waived": self.inventory["coverage"]["waived"],
                "expired_waivers": self.inventory["coverage"]["expired_waivers"],
                "unmatched_required": self.inventory["coverage"]["unmatched_required"],
            },
            "suites": {
                "total": len(self.inventory["suites"]),
                "ids": [suite["id"] for suite in self.inventory["suites"]],
                "items": self.inventory["suites"],
            },
            "runs": {
                "total": len(runs),
                "by_status": by_status,
                "recent": runs[:8],
            },
            "matrices": {
                "total": len(matrices),
                "items": matrices[:8],
            },
            "suite_results": {
                "total": len(suite_results),
                "items": suite_results[:8],
            },
            "test_plans": {
                "total": len(matrices) + len(suite_results),
                "items": self.test_plans()["plans"][:8],
            },
        }

    def collections(self) -> dict[str, Any]:
        if self._collection_cache is None:
            self._collection_cache = self._collection_rows()
        return {
            "schema": "flowwright.console.collections/v1",
            "collections": self._collection_cache,
        }

    def _collection_dirs(self) -> list[Path]:
        seen: set[Path] = set()
        directories: list[Path] = []
        candidates: list[Path] = []
        if self.workspace.path is not None:
            candidates.append(self.workspace.path.parent / "suites")
        for root in self.workspace.roots:
            candidates.append(root)
            candidates.append(root.parent / "suites")
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = candidate
            if resolved in seen or not resolved.is_dir():
                continue
            seen.add(resolved)
            directories.append(resolved)
        return directories

    def _collection_rows(self) -> list[dict[str, Any]]:
        known = set(self._flows)
        rows: list[dict[str, Any]] = []
        suite_ids: set[str] = set()
        for suite in self.inventory.get("suites", []):
            if not isinstance(suite, Mapping):
                continue
            suite_id = str(suite.get("id") or "")
            suite_ids.add(suite_id)
            flows = [flow_id for flow_id in suite.get("flows", []) if flow_id in known]
            rows.append({
                "kind": "suite",
                "legacy_matrix": False,
                "id": suite_id,
                "key": f"suite:{suite.get('path') or suite_id}",
                "title": suite_id,
                "path": suite.get("path"),
                "tags": list(suite.get("tags", [])),
                "flows": flows,
                "flow_count": len(flows),
            })
        directories = self._collection_dirs()
        documents: dict[str, dict[str, Any]] | None = None
        for directory in directories:
            for path in sorted(directory.glob("*.suite.json")):
                try:
                    suite = load_suite(path)
                except FlowwrightError:
                    continue
                if suite.id in suite_ids:
                    continue
                suite_ids.add(suite.id)
                if documents is None:
                    documents = flow_documents(self.workspace)
                try:
                    plan = resolve_suite(suite, documents)
                    flows = [flow_id for flow_id in plan.flows if flow_id in known]
                except FlowwrightError:
                    flows = []
                relative = _display_relative(path, self.workspace.root)
                rows.append({
                    "kind": "suite",
                    "legacy_matrix": False,
                    "id": suite.id,
                    "key": f"suite:{relative}",
                    "title": suite.id,
                    "path": relative,
                    "tags": list(suite.tags),
                    "flows": flows,
                    "flow_count": len(flows),
                })
        for directory in directories:
            for path in sorted(directory.glob("*.matrix.json")):
                try:
                    document = load_matrix(path)
                except FlowwrightError:
                    continue
                relative = _display_relative(path, self.workspace.root)
                matrix_id = path.name[: -len(".matrix.json")]
                flows = [
                    flow_id for flow_id in document.get("flows", [])
                    if isinstance(flow_id, str) and flow_id in known
                ]
                axes = [
                    str(axis.get("name"))
                    for axis in document.get("axes", [])
                    if isinstance(axis, Mapping) and isinstance(axis.get("name"), str)
                ]
                rows.append({
                    "kind": "suite",
                    "legacy_matrix": True,
                    "source": "matrix",
                    "id": matrix_id,
                    "key": f"suite:{relative}",
                    "title": matrix_id,
                    "path": relative,
                    "tags": [],
                    "axes": axes,
                    "flows": flows,
                    "flow_count": len(flows),
                })
        rows.sort(key=lambda row: (str(row.get("id")), str(row.get("key"))))
        return rows

    def flow_detail(self, flow_id: str) -> dict[str, Any]:
        row = self._flows.get(flow_id)
        if row is None:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        try:
            document, _ = load_flow(flow_id, self.workspace)
        except InputError as error:
            raise ConsoleError(404, str(error)) from error
        return {
            "schema": "flowwright.console.flow/v1",
            "path": row["path"],
            "inventory": row,
            "flow": document,
            "graph": build_graph(document, self.workspace),
        }

    def editor_schema(self) -> dict[str, Any]:
        flow_schema = schema.load_schema("flow")
        return {
            "schema": "flowwright.console.editor/v1",
            "kinds": list(ir.NODE_KINDS),
            "step": flow_schema.get("$defs", {}).get("step", {}),
            "assertion": flow_schema.get("$defs", {}).get("assertion", {}),
            "actions": self.workspace.catalog.snapshot().get("actions", []),
        }

    def _flow_file_path(self, flow_id: str) -> tuple[Path, dict[str, Any]]:
        row = self._flows.get(flow_id)
        if row is None:
            raise ConsoleError(404, f"unknown Flow: {flow_id}")
        if self.workspace.path is None:
            raise ConsoleError(400, "workspace was not loaded from a file")
        relative = row.get("path")
        if not isinstance(relative, str) or not relative:
            raise ConsoleError(400, f"Flow {flow_id!r} has no workspace-relative path")
        root = self.workspace.root.resolve()
        path = (root / relative).resolve()
        try:
            path.relative_to(root)
        except ValueError as error:
            raise ConsoleError(400, "Flow path escapes the workspace root") from error
        if not path.is_file():
            raise ConsoleError(404, f"Flow file not found: {relative}")
        return path, row

    def flow_document(self, flow_id: str) -> dict[str, Any]:
        path, row = self._flow_file_path(flow_id)
        try:
            document = source.parse_flow_file(path)
        except (OSError, source.FlowSourceError) as error:
            raise ConsoleError(400, f"cannot read Flow {flow_id!r}: {error}") from error
        if not isinstance(document, dict):
            raise ConsoleError(400, f"Flow {flow_id!r} document must be an object")
        source_format = source.flow_format(path)
        return {
            "schema": "flowwright.console.flow-document/v1",
            "id": flow_id,
            "path": row.get("path"),
            "format": source_format,
            "editable": source_format == "json" and path.name.endswith(".flow.json"),
            "document": document,
            "graph": build_graph(document, self.workspace),
        }

    def save_flow_document(
        self, flow_id: str, body: Mapping[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        path, row = self._flow_file_path(flow_id)
        if not path.name.endswith(".flow.json"):
            raise ConsoleError(400, "the editor saves only *.flow.json Flow sources")
        document = body.get("document")
        if not isinstance(document, dict):
            raise ConsoleError(400, "save body needs a 'document' object")
        if document.get("id") != flow_id:
            raise ConsoleError(400, f"Flow id must remain {flow_id!r}")
        try:
            formatted = fmt.serialize_document(document, "json")
        except (TypeError, ValueError) as error:
            raise ConsoleError(400, f"Flow document cannot be canonicalized: {error}") from error
        findings = lint_files(
            [path],
            roots=self.workspace.roots,
            catalog=self.workspace.catalog,
            texts={path: formatted},
            check_format=True,
            provider_capabilities=self.workspace.provider_capabilities,
        )
        diagnostics = [finding.as_dict() for finding in findings]
        if findings:
            return 422, {
                "schema": "flowwright.console.flow-save/v1",
                "ok": False,
                "id": flow_id,
                "path": row.get("path"),
                "diagnostics": diagnostics,
            }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(formatted, encoding="utf-8")
        os.replace(temporary, path)
        self.inventory = build_inventory(self.workspace)
        self._flows = {row["id"]: row for row in self.inventory["flows"]}
        self._collection_cache = None
        return 200, {
            "schema": "flowwright.console.flow-save/v1",
            "ok": True,
            "id": flow_id,
            "path": row.get("path"),
            "diagnostics": [],
            "document": json.loads(formatted),
        }

    def runs(self) -> dict[str, Any]:
        return {"schema": "flowwright.console.runs/v1", "runs": self._run_rows()}

    def history(self) -> dict[str, Any]:
        root = self.workspace.artifact_root
        if root is None:
            return {
                "schema": HISTORY_SCHEMA,
                "root": None,
                "total": 0,
                "total_bytes": 0,
                "by_kind": {},
                "entries": [],
            }
        if not root.is_dir():
            return {
                "schema": HISTORY_SCHEMA,
                "root": str(root.resolve()),
                "total": 0,
                "total_bytes": 0,
                "by_kind": {},
                "entries": [],
            }
        return history_report(root)

    def prune_history(self, document: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(document) - {"older_than_days", "keep", "kinds", "dry_run"}
        if unknown:
            raise ConsoleError(400, f"unknown prune field(s): {sorted(unknown)!r}")
        root = self.workspace.artifact_root
        if root is None:
            raise ConsoleError(400, "workspace has no artifact_root")
        if not root.is_dir():
            raise ConsoleError(400, f"artifacts directory does not exist: {root}")
        kinds = document.get("kinds")
        if kinds is not None and not isinstance(kinds, list):
            raise ConsoleError(400, "'kinds' must be a list of run/suite/matrix")
        dry_run = document.get("dry_run", False)
        if not isinstance(dry_run, bool):
            raise ConsoleError(400, "'dry_run' must be a boolean")
        try:
            return prune_history(
                root,
                older_than_days=document.get("older_than_days"),
                keep=document.get("keep"),
                kinds=kinds,
                dry_run=dry_run,
            )
        except ValueError as error:
            raise ConsoleError(400, str(error)) from error

    def _root(self) -> Path | None:
        root = self.workspace.artifact_root
        if root is None or not root.is_dir():
            return None
        return root.resolve()

    def _run_rows(self) -> list[dict[str, Any]]:
        root = self._root()
        if root is None:
            return []
        rows: list[dict[str, Any]] = []
        for directory in root.iterdir():
            if not directory.is_dir() or not directory.resolve().is_relative_to(root):
                continue
            if not (directory / "outcome.json").is_file() and not (directory / "manifest.json").is_file():
                continue
            outcome = _read_json(directory / "outcome.json")
            manifest = _read_json(directory / "manifest.json")
            outcome = outcome if isinstance(outcome, dict) else {}
            manifest = manifest if isinstance(manifest, dict) else {}
            try:
                modified = directory.stat().st_mtime
            except OSError:
                modified = 0.0
            rows.append({
                "name": directory.name,
                "modified": modified,
                "flow_id": outcome.get("flow_id") or manifest.get("flow_id"),
                "status": outcome.get("status"),
                "exit_code": outcome.get("exit_code"),
                "error_category": outcome.get("error_category"),
                "error": outcome.get("error"),
                "flow_hash": outcome.get("flow_hash") or manifest.get("flow_hash"),
            })
        rows.sort(key=lambda row: (row["modified"], row["name"]), reverse=True)
        return rows

    def run_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        manifest = _read_json(directory / "manifest.json")
        outcome = _read_json(directory / "outcome.json")
        trace = _read_trace(directory / "trace.jsonl")
        files = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or not path.resolve().is_relative_to(directory):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files.append({"path": path.relative_to(directory).as_posix(), "size": size})
        recording = self._recording_for(directory, manifest)
        otel = self._otel_for(directory, manifest, trace, outcome)
        return {
            "schema": "flowwright.console.run/v1",
            "name": directory.name,
            "manifest": manifest,
            "outcome": outcome,
            "trace": trace,
            "files": files,
            "screenshots": self._screenshots(directory, manifest, trace),
            "recording": recording,
            "otel": None if otel is None else {k: v for k, v in otel.items() if k != "document"},
        }

    def _screenshots(
        self,
        directory: Path,
        manifest: Mapping[str, Any],
        trace: list[Any],
    ) -> list[dict[str, Any]]:
        raw_entries = manifest.get("artifact_index")
        entries: list[dict[str, Any]] = []
        if isinstance(raw_entries, list):
            entries = [entry for entry in raw_entries if isinstance(entry, dict)]
        if not entries:
            entries = [
                event["detail"]
                for event in trace
                if isinstance(event, dict)
                and event.get("kind") == "artifact"
                and isinstance(event.get("detail"), dict)
            ]
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            relative = entry.get("path")
            if not isinstance(relative, str) or not relative or relative in seen:
                continue
            media_type = str(entry.get("media_type") or "")
            role = str(entry.get("role") or "")
            is_image = media_type.startswith("image/") or relative.lower().endswith(
                (".png", ".jpg", ".jpeg", ".webp", ".bmp")
            )
            if not is_image and "screenshot" not in role:
                continue
            candidate = (directory / relative).resolve()
            if not candidate.is_relative_to(directory) or not candidate.is_file():
                continue
            seen.add(relative)
            row: dict[str, Any] = {
                "name": entry.get("name") or candidate.name,
                "path": relative,
                "media_type": media_type or "image/png",
                "role": role or "screenshot",
                "label": entry.get("label") or "",
                "context": entry.get("context") or "default",
                "pointer": entry.get("pointer") or "",
            }
            if entry.get("step_id"):
                row["step_id"] = entry["step_id"]
            rows.append(row)
        image_suffixes = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            try:
                resolved_path = path.resolve()
                if not resolved_path.is_relative_to(directory):
                    continue
                relative = resolved_path.relative_to(directory).as_posix()
            except OSError:
                continue
            if relative in seen or path.suffix.lower() not in image_suffixes:
                continue
            rows.append({
                "name": path.stem,
                "path": relative,
                "media_type": _CONTENT_TYPES.get(path.suffix.lower(), "image/png"),
                "role": "screenshot",
                "label": "",
                "context": "default",
                "pointer": "",
            })
        return rows

    def run_otel(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        manifest = _read_json(directory / "manifest.json")
        outcome = _read_json(directory / "outcome.json")
        trace = _read_trace(directory / "trace.jsonl")
        otel = self._otel_for(directory, manifest, trace, outcome)
        if otel is None:
            raise ConsoleError(404, f"no OTel document for run: {name}")
        return {
            "schema": "flowwright.console.otel/v1",
            "name": directory.name,
            "source": otel["source"],
            "path": otel["path"],
            "problems": otel["problems"],
            "document": otel["document"],
        }

    def _allowed_artifact_path(self, value: Any) -> Path | None:
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = self.workspace.root / path
        try:
            resolved = path.resolve()
        except OSError:
            return None
        roots = [self.workspace.root.resolve()]
        artifact_root = self._root()
        if artifact_root is not None:
            roots.append(artifact_root)
        if not any(resolved.is_relative_to(root) for root in roots):
            return None
        return resolved if resolved.is_file() else None

    def _recording_for(
        self, directory: Path, manifest: Any
    ) -> dict[str, Any] | None:
        candidates: list[tuple[str, Path]] = []
        if isinstance(manifest, dict) and manifest.get("recording"):
            resolved = self._allowed_artifact_path(manifest.get("recording"))
            if resolved is not None:
                candidates.append((str(manifest["recording"]), resolved))
        for path in sorted(directory.glob("*.json")):
            if path.name in ("manifest.json", "outcome.json", "failure-bundle.json"):
                continue
            candidates.append((path.name, path))
        seen: set[Path] = set()
        for source, path in candidates:
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            document = _read_json(path)
            if isinstance(document, dict) and document.get("schema") == "flowwright.recording/v1":
                return {"source": source, "document": document}
        return None

    def _otel_for(
        self,
        directory: Path,
        manifest: Any,
        trace: list[Any],
        outcome: Any,
    ) -> dict[str, Any] | None:
        document: Any = None
        source = ""
        path_label: str | None = None
        if isinstance(manifest, dict) and manifest.get("otel"):
            resolved = self._allowed_artifact_path(manifest.get("otel"))
            if resolved is not None:
                candidate = _read_json(resolved)
                if isinstance(candidate, dict) and isinstance(candidate.get("resourceSpans"), list):
                    document = candidate
                    source = "file"
                    try:
                        path_label = resolved.relative_to(directory).as_posix()
                    except ValueError:
                        try:
                            path_label = resolved.relative_to(self.workspace.root.resolve()).as_posix()
                        except ValueError:
                            path_label = resolved.name
        if document is None:
            for path in sorted(directory.glob("*.json")):
                if path.name in ("manifest.json", "outcome.json", "failure-bundle.json"):
                    continue
                candidate = _read_json(path)
                if isinstance(candidate, dict) and isinstance(candidate.get("resourceSpans"), list):
                    document = candidate
                    source = "file"
                    path_label = path.name
                    break
        if document is None and trace:
            flow_id = ""
            if isinstance(outcome, dict):
                flow_id = str(outcome.get("flow_id") or "")
            if not flow_id and isinstance(manifest, dict):
                flow_id = str(manifest.get("flow_id") or "")
            try:
                events = [
                    TraceEvent(
                        kind=str(event.get("kind", "?")),
                        flow_id=str(event.get("flow_id") or flow_id),
                        pointer=str(event.get("pointer") or ""),
                        status=str(event.get("status") or "ok"),
                        action=event.get("action") if isinstance(event.get("action"), str) else None,
                        detail=event.get("detail") if isinstance(event.get("detail"), dict) else None,
                        time_unix_nano=int(event.get("time_unix_nano") or 0),
                    )
                    for event in trace
                    if isinstance(event, dict)
                ]
                if events:
                    document = build_document(events, flow_id=flow_id)
                    source = "derived"
                    path_label = None
            except (TypeError, ValueError):
                document = None
        if not isinstance(document, dict):
            return None
        spans = []
        for resource in document.get("resourceSpans", []):
            if not isinstance(resource, dict):
                continue
            for scope in resource.get("scopeSpans", []):
                if not isinstance(scope, dict):
                    continue
                for span in scope.get("spans", []):
                    if not isinstance(span, dict):
                        continue
                    code = (span.get("status") or {}).get("code", 0)
                    try:
                        duration_ns = int(span.get("endTimeUnixNano", 0)) - int(
                            span.get("startTimeUnixNano", 0)
                        )
                    except (TypeError, ValueError):
                        duration_ns = 0
                    spans.append({
                        "name": span.get("name"),
                        "status": {1: "ok", 2: "error"}.get(code, "unset"),
                        "events": [event.get("name") for event in span.get("events", []) if isinstance(event, dict)],
                        "duration_ms": round(max(0, duration_ns) / 1_000_000, 3),
                    })
        return {
            "source": source,
            "path": path_label,
            "problems": validate_otel(document),
            "span_count": len(spans),
            "event_count": sum(len(span["events"]) for span in spans),
            "spans": spans,
            "document": document,
        }

    def _summary_rows(self, schema: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        root = self._root()
        if root is None:
            return []
        rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for directory in root.iterdir():
            if not directory.is_dir() or not directory.resolve().is_relative_to(root):
                continue
            summary_path = directory / "summary.json"
            document = _read_json(summary_path)
            if not isinstance(document, dict) or document.get("schema") != schema:
                continue
            try:
                modified = summary_path.stat().st_mtime
            except OSError:
                modified = 0.0
            rows.append(({"directory": directory.name, "modified": modified}, document))
        rows.sort(key=lambda item: (item[0]["modified"], item[0]["directory"]), reverse=True)
        return rows

    def _matrix_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for meta, summary in self._summary_rows(MATRIX_SUMMARY_SCHEMA):
            rows.append({
                "name": meta["directory"],
                "modified": meta["modified"],
                "matrix_id": summary.get("matrix_id"),
                "exit_code": summary.get("exit_code"),
                "totals": summary.get("totals"),
                "shard": summary.get("shard"),
                "suite": summary.get("suite"),
                "flows": (summary.get("matrix") or {}).get("flows", []),
                "cell_count": len(summary.get("cells", [])),
            })
        return rows

    def _suite_result_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for meta, summary in self._summary_rows(SUITE_SUMMARY_SCHEMA):
            suite = summary.get("suite") if isinstance(summary.get("suite"), dict) else {}
            rows.append({
                "name": meta["directory"],
                "modified": meta["modified"],
                "id": suite.get("id"),
                "title": suite.get("title"),
                "tags": suite.get("tags", []),
                "exit_code": summary.get("exit_code"),
                "totals": summary.get("totals"),
                "flows": summary.get("flows", []),
                "entry_count": len(summary.get("entries", [])),
            })
        return rows

    def test_plans(self) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for row in self._suite_result_rows():
            rows.append({
                **row,
                "kind": "suite",
                "plan_id": row.get("id"),
                "legacy_matrix": False,
                "entry_count": row.get("entry_count", 0),
                "flows": row.get("flows", []),
                "tags": row.get("tags", []),
            })
        for row in self._matrix_rows():
            rows.append({
                "name": row["name"],
                "modified": row["modified"],
                "kind": "legacy-matrix",
                "plan_id": row.get("matrix_id"),
                "title": "Legacy matrix",
                "legacy_matrix": True,
                "suite": row.get("suite"),
                "exit_code": row.get("exit_code"),
                "totals": row.get("totals"),
                "shard": row.get("shard"),
                "flows": row.get("flows", []),
                "tags": [],
                "entry_count": row.get("cell_count", 0),
            })
        rows.sort(key=lambda row: (row.get("modified", 0.0), row.get("name", "")), reverse=True)
        return {"schema": "flowwright.console.test-plans/v1", "plans": rows}

    def test_plan_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") not in (
            MATRIX_SUMMARY_SCHEMA,
            SUITE_SUMMARY_SCHEMA,
        ):
            raise ConsoleError(404, f"unknown test plan: {name}")
        legacy = summary.get("schema") == MATRIX_SUMMARY_SCHEMA
        return {
            "schema": "flowwright.console.test-plan/v1",
            "name": directory.name,
            "kind": "legacy-matrix" if legacy else "suite",
            "legacy_matrix": legacy,
            "summary": summary,
        }

    def matrices(self) -> dict[str, Any]:
        return {"schema": "flowwright.console.matrices/v1", "matrices": self._matrix_rows()}

    def suite_results(self) -> dict[str, Any]:
        return {
            "schema": "flowwright.console.suite-results/v1",
            "suites": self._suite_result_rows(),
        }

    def matrix_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") != MATRIX_SUMMARY_SCHEMA:
            raise ConsoleError(404, f"unknown matrix: {name}")
        return {
            "schema": "flowwright.console.matrix/v1",
            "name": directory.name,
            "summary": summary,
        }

    def suite_result_detail(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        summary = _read_json(directory / "summary.json")
        if not isinstance(summary, dict) or summary.get("schema") != SUITE_SUMMARY_SCHEMA:
            raise ConsoleError(404, f"unknown suite result: {name}")
        return {
            "schema": "flowwright.console.suite-result/v1",
            "name": directory.name,
            "summary": summary,
        }

    def _snapshot(self, name: str) -> dict[str, Any]:
        directory = self._run_directory(name)
        outcome = _read_json(directory / "outcome.json")
        manifest = _read_json(directory / "manifest.json")
        outcome = outcome if isinstance(outcome, dict) else {}
        manifest = manifest if isinstance(manifest, dict) else {}
        files: dict[str, int] = {}
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or not path.resolve().is_relative_to(directory):
                continue
            try:
                files[path.relative_to(directory).as_posix()] = path.stat().st_size
            except OSError:
                continue
        try:
            modified = directory.stat().st_mtime
        except OSError:
            modified = 0.0
        return {
            "name": directory.name,
            "outcome": outcome,
            "manifest": manifest,
            "trace": _read_trace(directory / "trace.jsonl"),
            "files": files,
            "modified": modified,
        }

    def compare_runs(self, left_name: str, right_name: str) -> dict[str, Any]:
        left = self._snapshot(left_name)
        right = self._snapshot(right_name)

        def side(snapshot: dict[str, Any]) -> dict[str, Any]:
            outcome = snapshot["outcome"]
            manifest = snapshot["manifest"]
            return {
                "name": snapshot["name"],
                "flow_id": outcome.get("flow_id") or manifest.get("flow_id"),
                "provider": manifest.get("provider"),
                "modified": snapshot["modified"],
                "status": outcome.get("status"),
                "exit_code": outcome.get("exit_code"),
                "error_category": outcome.get("error_category"),
                "error": outcome.get("error"),
                "flow_hash": outcome.get("flow_hash") or manifest.get("flow_hash"),
                "registry_hash": outcome.get("registry_hash") or manifest.get("registry_hash"),
                "event_count": len(snapshot["trace"]),
                "file_count": len(snapshot["files"]),
            }

        def verdict(snapshot: dict[str, Any]) -> dict[str, Any]:
            outcome = snapshot["outcome"]
            return {
                key: outcome.get(key)
                for key in (
                    "status", "exit_code", "error_category", "error", "cleanup_error",
                    "cleanup_category", "failure_capture", "soft_failures", "close",
                )
            }

        def normalized(event: Any) -> Any:
            if not isinstance(event, dict):
                return event
            return {key: value for key, value in event.items() if key != "time_unix_nano"}

        def first_difference() -> dict[str, Any] | None:
            left_trace = left["trace"]
            right_trace = right["trace"]
            for index in range(max(len(left_trace), len(right_trace))):
                left_event = left_trace[index] if index < len(left_trace) else None
                right_event = right_trace[index] if index < len(right_trace) else None
                if normalized(left_event) != normalized(right_event):
                    return {"index": index, "left": left_event, "right": right_event}
            return None

        left_verdict = verdict(left)
        right_verdict = verdict(right)
        left_side = side(left)
        right_side = side(right)
        difference = first_difference()
        counts: dict[str, list[int]] = {}
        for snapshot, position in ((left, 0), (right, 1)):
            for event in snapshot["trace"]:
                kind = str(event.get("kind") if isinstance(event, dict) else "unparsed")
                counts.setdefault(kind, [0, 0])[position] += 1
        by_kind = [
            {"kind": kind, "left": pair[0], "right": pair[1], "delta": pair[1] - pair[0]}
            for kind, pair in sorted(counts.items())
        ]
        left_files = left["files"]
        right_files = right["files"]
        file_diff = {
            "changed": False,
            "only_left": sorted(set(left_files) - set(right_files)),
            "only_right": sorted(set(right_files) - set(left_files)),
            "changed_paths": sorted(
                path for path in set(left_files) & set(right_files)
                if left_files[path] != right_files[path]
            ),
        }
        file_diff["changed"] = bool(
            file_diff["only_left"] or file_diff["only_right"] or file_diff["changed_paths"]
        )
        return {
            "schema": "flowwright.console.compare/v1",
            "left": left_side,
            "right": right_side,
            "same_flow": left_side["flow_id"] == right_side["flow_id"],
            "same_flow_hash": left_side["flow_hash"] == right_side["flow_hash"],
            "same_registry_hash": left_side["registry_hash"] == right_side["registry_hash"],
            "verdict": {
                "left": left_verdict,
                "right": right_verdict,
                "changed": left_verdict != right_verdict,
            },
            "trace": {
                "changed": difference is not None,
                "left_events": len(left["trace"]),
                "right_events": len(right["trace"]),
                "by_kind": by_kind,
                "first_difference": difference,
            },
            "files": file_diff,
        }

    def run_file(self, name: str, relative: str) -> Response:
        directory = self._run_directory(name)
        try:
            target = (directory / unquote(relative)).resolve()
        except (OSError, ValueError) as error:
            raise ConsoleError(404, f"no such evidence file: {relative}") from error
        if not target.is_relative_to(directory) or not target.is_file():
            raise ConsoleError(404, f"no such evidence file: {relative}")
        suffix = target.suffix.lower()
        content_type = _CONTENT_TYPES.get(suffix) or mimetypes.guess_type(target.name)[0] or (
            "application/octet-stream"
        )
        body = target.read_bytes()
        if suffix == ".json":
            try:
                parsed = json.loads(body.decode("utf-8"))
                body = (
                    json.dumps(self.redactor.redact(parsed), indent=2, ensure_ascii=False) + "\n"
                ).encode("utf-8")
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = self.redactor.redact_text(
                    body.decode("utf-8", errors="replace")
                ).encode("utf-8")
        elif suffix == ".jsonl":
            lines: list[str] = []
            for line in body.decode("utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    value = self.redactor.redact(json.loads(line))
                    lines.append(json.dumps(value, ensure_ascii=False))
                except json.JSONDecodeError:
                    lines.append(self.redactor.redact_text(line))
            body = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
        elif content_type.startswith("text/"):
            body = self.redactor.redact_text(body.decode("utf-8", errors="replace")).encode("utf-8")
        return Response(200, content_type, body)

    def _run_directory(self, name: str) -> Path:
        root = self._root()
        if root is None or not name or "/" in name or name in (".", ".."):
            raise ConsoleError(404, f"unknown run: {name}")
        candidate = root / name
        if candidate.resolve().is_relative_to(root) and candidate.is_dir():
            return candidate.resolve()
        matches: list[Path] = []
        for path in root.rglob("*"):
            if path.name != name or not path.is_dir():
                continue
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                matches.append(resolved)
        if matches:
            matches.sort(key=lambda path: path.stat().st_mtime, reverse=True)
            return matches[0]
        raise ConsoleError(404, f"unknown run: {name}")


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "FlowwrightConsole/1.2"

    def _send(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if response.body:
            self.wfile.write(response.body)

    def _handle(self, action) -> None:
        try:
            response = action()
        except ConsoleError as error:
            response = _error_response(error)
        except Exception as error:  # a console bug must answer, not kill the connection
            print(f"flowwright console: {type(error).__name__}: {error}", flush=True)
            response = _error_response(ConsoleError(500, "internal console error"))
        self._send(response)

    def _loopback_client(self) -> bool:
        try:
            address = ipaddress.ip_address(str(self.client_address[0]).split("%", 1)[0])
            mapped = getattr(address, "ipv4_mapped", None)
            if mapped is not None:
                address = mapped
            return address.is_loopback
        except ValueError:
            return False

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        self._handle(
            lambda: self.server.state.respond(parsed.path, parsed.query)  # type: ignore[attr-defined]
        )

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)

        def process() -> Response:
            if not self._loopback_client():
                raise ConsoleError(403, "console writes are loopback-only")
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else 0
            except ValueError as error:
                raise ConsoleError(400, "invalid Content-Length") from error
            if length < 0:
                raise ConsoleError(400, "invalid Content-Length")
            if length > _MAX_BODY_BYTES:
                raise ConsoleError(413, "request body is too large")
            body = self.rfile.read(length) if length else b""
            return self.server.state.respond_post(  # type: ignore[attr-defined]
                parsed.path, body, self.headers.get("Content-Type", "")
            )

        self._handle(process)

    def log_message(self, _format: str, *args: Any) -> None:
        pass


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], state: ConsoleState) -> None:
        super().__init__(address, ConsoleHandler)
        self.state = state

    def server_close(self) -> None:
        state = getattr(self, "state", None)
        if state is not None:
            state.close()
        super().server_close()


def create_server(
    workspace: Workspace | Path, host: str = "127.0.0.1", port: int = 0
) -> ConsoleServer:
    if not isinstance(workspace, Workspace):
        workspace = load_workspace(Path(workspace))
    return ConsoleServer((host, port), ConsoleState(workspace))


def serve(workspace: Path, host: str = "127.0.0.1", port: int = 0, open_browser: bool = False) -> int:
    server = create_server(workspace, host, port)
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{server.server_address[1]}/"
    print(f"flowwright console: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
