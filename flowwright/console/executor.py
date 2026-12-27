"""Serial console execution queue and its worker runner."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from ..catalog import build_graph, build_inventory, flow_documents, iter_steps, load_flow
from ..errors import FlowwrightError, InputError
from ..history import HISTORY_SCHEMA, history_report, prune_history
from ..matrix import SUMMARY_SCHEMA as MATRIX_SUMMARY_SCHEMA, load_matrix
from ..otel import build_document, validate as validate_otel
from ..process_control import new_process_group_kwargs, terminate_process_tree
from ..suite import SUMMARY_SCHEMA as SUITE_SUMMARY_SCHEMA, load_suite, resolve_suite
from ..trace import TraceEvent
from ..workspace import Workspace
from .common import (
    PACKAGE_ROOT,
    ConsoleError,
    Response,
    _CONTENT_TYPES,
    _MAX_BODY_BYTES,
    _MAX_RECENT_EXECUTIONS,
    _display_relative,
    _error_response,
    _execution_environment,
    _json_response,
    _read_json,
    _read_trace,
    _tail,
    _text_value,
)
from .progress import _ProgressTracker, _flow_progress_metadata, _present_progress


class ConsoleExecutor:
    """One serial queue of managed Flowwright workers for the console."""

    def __init__(self, workspace: Workspace, flows: Mapping[str, Mapping[str, Any]]) -> None:
        if workspace.path is None:
            raise ValueError("console execution requires a workspace loaded from a file")
        if workspace.artifact_root is None:
            raise ValueError("console execution requires a workspace artifact_root")
        self.workspace = workspace
        self.flows = flows
        self._flow_metadata = _flow_progress_metadata(workspace)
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
                        execution_id=str(job["id"]),
                        flow_index=index + 1,
                        flow_total=len(job["items"]),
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
        *,
        execution_id: str | None = None,
        flow_index: int | None = None,
        flow_total: int | None = None,
    ) -> dict[str, Any]:
        if self.workspace.path is None or self.workspace.artifact_root is None:
            return {
                "status": "error",
                "exit_code": None,
                "run_name": None,
                "error": "workspace is missing path or artifact_root",
                "error_category": "infrastructure",
            }
        request = {
            "workspace_path": str(self.workspace.path),
            "artifact_root": str(self.workspace.artifact_root),
            "flow_id": flow_id,
            "approvals": list(approvals),
            "execution_id": execution_id,
            "flow_index": flow_index,
            "flow_total": flow_total,
        }
        argv = [sys.executable, "-m", "flowwright.console.worker"]
        tracker = (
            _ProgressTracker(time.time(), self._flow_metadata)
            if on_progress is not None
            else None
        )
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_execution_environment(),
                **new_process_group_kwargs(),
            )
        except OSError as error:
            return {
                "status": "error",
                "exit_code": None,
                "run_name": None,
                "error": f"cannot start console worker: {error}",
                "error_category": "infrastructure",
            }
        try:
            assert process.stdin is not None
            process.stdin.write(json.dumps(request).encode("utf-8"))
            process.stdin.close()
        except OSError:
            pass
        lines: queue.Queue[bytes | None] = queue.Queue()
        stderr_chunks: list[bytes] = []
        stderr_size = 0

        def read_stdout() -> None:
            try:
                assert process.stdout is not None
                for raw in process.stdout:
                    lines.put(raw)
            finally:
                lines.put(None)

        def read_stderr() -> None:
            nonlocal stderr_size
            assert process.stderr is not None
            for raw in process.stderr:
                if stderr_size < 8192:
                    stderr_chunks.append(raw)
                    stderr_size += len(raw)

        stdout_thread = threading.Thread(target=read_stdout, daemon=True)
        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        stdout_thread.start()
        stderr_thread.start()

        payload: dict[str, Any] | None = None
        cancelled = False

        def consume(raw: bytes) -> None:
            nonlocal payload
            if not raw.strip():
                return
            try:
                message = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return
            if not isinstance(message, Mapping):
                return
            kind = message.get("type")
            if kind == "trace":
                event = message.get("event")
                if tracker is not None and isinstance(event, Mapping):
                    tracker.consume(event)
                    if on_progress is not None:
                        on_progress(tracker.snapshot())
            elif kind == "result":
                candidate = message.get("payload")
                if isinstance(candidate, Mapping):
                    payload = dict(candidate)

        while True:
            try:
                raw = lines.get(timeout=0.1)
            except queue.Empty:
                if process.poll() is not None:
                    stdout_thread.join(timeout=0.2)
                    try:
                        raw = lines.get(timeout=0.1)
                    except queue.Empty:
                        break
                else:
                    if cancel.is_set():
                        cancelled = True
                        terminate_process_tree(process, 2.0)
                        break
                    continue
            if raw is None:
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    terminate_process_tree(process, 2.0)
                break
            consume(raw)
            if cancel.is_set():
                cancelled = True
                terminate_process_tree(process, 2.0)
                break
        while True:
            try:
                raw = lines.get_nowait()
            except queue.Empty:
                break
            if raw is not None:
                consume(raw)
        if not cancelled:
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                terminate_process_tree(process, 2.0)
        stdout_thread.join(timeout=0.5)
        stderr_thread.join(timeout=0.5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        if cancelled:
            return {
                "status": "cancelled",
                "exit_code": process.returncode,
                "run_name": None,
                "error": None,
                "error_category": None,
            }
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
        if category is None and payload is not None and isinstance(payload.get("error_category"), str):
            category = payload["error_category"]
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
